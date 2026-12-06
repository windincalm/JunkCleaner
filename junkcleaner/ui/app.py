"""JunkCleaner 图形界面。

铁律：
1. 打开程序不扫描、不删除任何东西。
2. 「只读扫描」只做遍历与测量。
3. 没有一键清理；清理只处理你亲手勾选的条目，且要二次确认。
4. 默认全部进回收站；"直接删除"默认关闭。
"""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import queue
import subprocess
import threading
import tkinter as tk
from collections import Counter
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Dict, List, Optional, Sequence, Tuple

from .. import paths
from ..core import catalog, plain
from ..core.executor import ExecuteOptions, ExecuteReport, execute
from ..core.journal import Journal
from ..core.models import JunkItem, ScanReport, top_level_items
from ..core.scanner import ScanSession
from ..core.util import human_size
from ..probes import ProbeContext
from .selection import SelectionModel

APP_TITLE = "JunkCleaner — 垃圾清单 · 只读扫描 · 逐项选择"

STATE_ICON = {"all": "☑", "none": "☐", "partial": "▣"}
SAFETY_FG = {"A": "#1B7F3B", "B": "#A05A00", "C": "#B3261E"}

# 结果对话框三种颜色：失败红、拒绝灰、跳过中性（契约 §4：拒绝不许混进失败）
COLOR_FAILED = "#B3261E"
COLOR_REFUSED = "#8A8A8A"
COLOR_SKIPPED = "#4A5568"
SCAN_POLL_MS = 120          # 主线程轮询 ScanSession.status() 的间隔（契约 §3）


def _setup_dpi() -> None:
    """让 Tk 用真实像素坐标，避免高 DPI 下布局溢出。"""
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def fmt_time(ts: float) -> str:
    if not ts:
        return "—"
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "—"


def total_size_of(items: Sequence[JunkItem]) -> int:
    """体积求和统一走这里：父项在场时子项体积不再加一遍。

    口径与 `ScanReport.total_size` 完全一致（models.top_level_items）。数数不受影响，
    "共 N 项"仍然是行数——分类展开能数出来的东西不能因为去重而变少。
    """
    return sum(i.size for i in top_level_items(list(items)))


def pick_font(root: tk.Misc) -> str:
    try:
        families = set(tkfont.families(root))
    except Exception:
        families = set()
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"):
        if name in families:
            return name
    return "TkDefaultFont"


class ConfirmDialog(tk.Toplevel):
    """清理前的二次确认，默认焦点在「取消」。"""

    def __init__(self, master: tk.Misc, items: List[JunkItem], direct: bool, note: str) -> None:
        super().__init__(master)
        self.title("确认清理")
        self.result = False
        self.transient(master)
        self.geometry("760x540")

        total = total_size_of(items)
        head = tk.Frame(self, bg="#FFF4E5", padx=14, pady=12)
        head.pack(fill="x")
        tk.Label(head, text=f"即将处理 {len(items)} 项，合计 {human_size(total)}",
                 bg="#FFF4E5", font=(pick_font(self), 12, "bold")).pack(anchor="w")
        tk.Label(
            head,
            text=("删除方式：直接删除（不可还原）" if direct else "删除方式：移入回收站（可在回收站还原）")
            + f"　{note}",
            bg="#FFF4E5", justify="left", wraplength=700,
        ).pack(anchor="w", pady=(6, 0))

        body = tk.Frame(self, padx=14, pady=10)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="以下条目将被处理：", anchor="w").pack(fill="x")
        text = tk.Text(body, height=16, wrap="none", font=("Consolas", 9))
        scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for item in items[:300]:
            text.insert("end", f"{human_size(item.size):>9}  [{item.safety}]  {item.path}\n")
        if len(items) > 300:
            text.insert("end", f"... 另有 {len(items) - 300} 项\n")
        text.configure(state="disabled")

        btns = tk.Frame(self, padx=14, pady=10)
        btns.pack(fill="x")
        self._cancel_btn = ttk.Button(btns, text="取消（什么都不做）", command=self._cancel)
        self._cancel_btn.pack(side="right", padx=6)
        ttk.Button(btns, text="确认清理", command=self._confirm).pack(side="right", padx=6)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.grab_set()
        self._cancel_btn.focus_set()

    def _confirm(self) -> None:
        self.result = True
        self.destroy()

    def _cancel(self) -> None:
        self.result = False
        self.destroy()


class TextDialog(tk.Toplevel):
    """只读文本窗。

    content 可以是普通字符串，也可以是 [(行, tag), ...]——tag 用来给单行上色，
    失败红 / 拒绝灰 / 跳过一个颜色，让人一眼分清"真出错"和"按策略没动"。
    """

    def __init__(self, master: tk.Misc, title: str,
                 content: "str | Sequence[Tuple[str, str]]") -> None:
        super().__init__(master)
        self.title(title)
        self.transient(master)
        self.geometry("840x560")
        frame = tk.Frame(self, padx=12, pady=10)
        frame.pack(fill="both", expand=True)
        text = tk.Text(frame, wrap="none", font=("Consolas", 9))
        scroll = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        text.tag_configure("head", font=("Consolas", 9, "bold"))
        text.tag_configure("failed", foreground=COLOR_FAILED, font=("Consolas", 9, "bold"))
        text.tag_configure("refused", foreground=COLOR_REFUSED)
        text.tag_configure("skipped", foreground=COLOR_SKIPPED)
        self.text = text
        self._fill(content)
        text.configure(state="disabled")
        ttk.Button(self, text="关闭", command=self.destroy).pack(pady=(0, 10))
        self.bind("<Escape>", lambda _e: self.destroy())

    def _fill(self, content: "str | Sequence[Tuple[str, str]]") -> None:
        if isinstance(content, str):
            self.text.insert("1.0", content)
            return
        for line, tag in content:
            self.text.insert("end", f"{line}\n", (tag,) if tag else ())


class App(tk.Tk):
    def __init__(self) -> None:
        _setup_dpi()
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1180x780")
        self.minsize(980, 620)

        self.font_name = pick_font(self)
        self._set_window_icon()
        self.model = SelectionModel()
        self.report: Optional[ScanReport] = None
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self.filter_text = ""
        self.item_nodes: Dict[str, str] = {}
        self.cat_nodes: Dict[str, str] = {}
        self.detail_item: Optional[JunkItem] = None      # 详情面板此刻指向的条目（reveal 只认它）
        self.scan_session: Optional[ScanSession] = None
        self._scan_poll: Optional[str] = None            # after() 的句柄
        self._cancel_requested = False
        self._journal_note = ""                          # 审计库不可用时的说明，结果对话框照实写

        self._build_style()
        self._build_ui()
        self._refresh_footer()      # 空清单时预览/清理/导出一律禁用，别给"点了没反应"的按钮
        self._update_banner()
        self._set_status("点「只读扫描」开始。扫描只读取文件信息，不会修改或删除任何东西。")
        self.after(120, self._poll_queue)

    # ============ 样式 ============
    def _set_window_icon(self) -> None:
        candidates = []
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append(os.path.join(local, "JunkCleaner", "junkcleaner.ico"))
        candidates.append(os.path.join(paths.ASSETS_DIR, "junkcleaner.ico"))
        for ico in candidates:
            if ico and os.path.exists(ico):
                try:
                    self.iconbitmap(ico)
                    return
                except tk.TclError:
                    continue

    def _build_style(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Treeview", font=(self.font_name, 9), rowheight=26)
        style.configure("Treeview.Heading", font=(self.font_name, 9, "bold"))
        style.configure("Action.TButton", font=(self.font_name, 10, "bold"))

    # ============ 布局 ============
    def _build_ui(self) -> None:
        outer = ttk.Frame(self, padding=(10, 8))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(3, weight=1)

        modebar = tk.Frame(outer, bg="#F1F5FB", padx=12, pady=7)
        modebar.grid(row=0, column=0, sticky="ew")
        tk.Label(modebar, text="显示方式：", bg="#F1F5FB",
                 font=(self.font_name, 10, "bold")).pack(side="left")
        self.var_simple = tk.BooleanVar(value=True)
        self.radio_simple = tk.Radiobutton(
            modebar, text="简单模式 —— 只看零风险的，用大白话告诉你删了会怎样",
            variable=self.var_simple, value=True, command=self._on_mode_change,
            bg="#F1F5FB", activebackground="#F1F5FB", anchor="w", font=(self.font_name, 10),
        )
        self.radio_simple.pack(side="left", padx=(6, 18))
        self.radio_expert = tk.Radiobutton(
            modebar, text="专家模式 —— 显示全部条目与细节",
            variable=self.var_simple, value=False, command=self._on_mode_change,
            bg="#F1F5FB", activebackground="#F1F5FB", anchor="w", font=(self.font_name, 10),
        )
        self.radio_expert.pack(side="left")

        banner = tk.Frame(outer, bg="#EAF3FF", padx=12, pady=8)
        banner.grid(row=1, column=0, sticky="ew", pady=(6, 8))
        self.banner_label = tk.Label(banner, text="", bg="#EAF3FF", anchor="w",
                                     justify="left", wraplength=1200, font=(self.font_name, 10))
        self.banner_label.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        self.status_label = tk.Label(banner, textvariable=self.status_var, bg="#EAF3FF",
                                     fg="#4A5568", anchor="w", justify="left",
                                     wraplength=1200, font=(self.font_name, 9))
        self.status_label.pack(fill="x", pady=(4, 0))
        # 扫描进度条：只在扫描时有数值，平时归零，不占额外一行
        self.progress = ttk.Progressbar(banner, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(6, 0))

        bar = ttk.Frame(outer)
        bar.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.btn_scan = ttk.Button(bar, text="只读扫描", command=self._start_scan, style="Action.TButton")
        self.btn_scan.pack(side="left")
        # 取消扫描：非扫描态禁用，扫描中才可点（契约 §3）
        self.btn_cancel_scan = ttk.Button(bar, text="取消扫描", command=self._cancel_scan,
                                          state="disabled")
        self.btn_cancel_scan.pack(side="left", padx=(6, 0))
        self.btn_clear = ttk.Button(bar, text="全部取消勾选", command=self._clear_selection)
        self.btn_clear.pack(side="left", padx=(8, 0))
        self.btn_pick_safe = ttk.Button(bar, text="帮我勾上全部零风险项",
                                        command=self._select_safe_items, state="disabled")
        self.btn_pick_safe.pack(side="left", padx=(8, 0))

        self.var_big = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="扫描大文件（慢）", variable=self.var_big).pack(side="left", padx=(16, 0))
        self.var_direct = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="A 级缓存直接删除（不进回收站）",
                        variable=self.var_direct).pack(side="left", padx=(12, 0))

        ttk.Label(bar, text="保留最近修改(分钟)：").pack(side="left", padx=(16, 2))
        self.var_keep = tk.StringVar(value="15")
        ttk.Spinbox(bar, from_=0, to=1440, width=5, textvariable=self.var_keep).pack(side="left")

        ttk.Label(bar, text="过滤：").pack(side="left", padx=(16, 2))
        self.var_filter = tk.StringVar()
        self.filter_entry = ttk.Entry(bar, textvariable=self.var_filter, width=20)
        self.filter_entry.pack(side="left")
        self.filter_entry.bind("<KeyRelease>", self._on_filter_change)

        # 底部按钮先放，保证不被挤掉
        footer = ttk.Frame(outer)
        footer.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        self.btn_preview = ttk.Button(footer, text="预览（dry-run）", command=self._preview)
        self.btn_preview.pack(side="right", padx=(6, 0))
        self.btn_clean = ttk.Button(footer, text="清理所选…", command=self._clean,
                                    style="Action.TButton", state="disabled")
        self.btn_clean.pack(side="right", padx=(6, 0))
        self.btn_export = ttk.Button(footer, text="导出清单", command=self._export, state="disabled")
        self.btn_export.pack(side="right", padx=(6, 0))
        self.stats_var = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.stats_var, anchor="w").pack(side="left")

        paned = ttk.Panedwindow(outer, orient="vertical")
        paned.grid(row=3, column=0, sticky="nsew")

        left = ttk.Frame(paned)
        columns = ("size", "safety", "state", "note")
        self.tree = ttk.Treeview(left, columns=columns, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="条目（点击名称前的方框选择）")
        self.tree.column("#0", width=380, minwidth=200, stretch=False)
        self.tree.heading("size", text="大小")
        self.tree.column("size", width=76, minwidth=66, anchor="e", stretch=False)
        self.tree.heading("safety", text="级别")
        self.tree.column("safety", width=86, minwidth=76, anchor="center", stretch=False)
        self.tree.heading("state", text="状态")
        self.tree.column("state", width=70, minwidth=60, anchor="center", stretch=False)
        self.tree.heading("note", text="说明")
        self.tree.column("note", width=300, minwidth=160, stretch=True)

        vsb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("parent", font=(self.font_name, 10, "bold"))
        self.tree.tag_configure("cat_safe", font=(self.font_name, 10, "bold"), foreground="#1B7F3B")
        self.tree.tag_configure("cat_rebuild", font=(self.font_name, 10, "bold"), foreground="#A05A00")
        self.tree.tag_configure("A", foreground=SAFETY_FG["A"])
        self.tree.tag_configure("B", foreground=SAFETY_FG["B"])
        self.tree.tag_configure("C", foreground=SAFETY_FG["C"])
        self.tree.tag_configure("protected", foreground="#8A8A8A")
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<space>", self._on_space)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        paned.add(left, weight=6)

        right = ttk.Labelframe(paned, text="详情")
        # 只对"当前详情指向的那一条"的 path 生效，不接受任何输入框/参数（契约 §3 的安全边界）
        self.btn_reveal = ttk.Button(right, text="在资源管理器中打开",
                                     command=self._reveal_current, state="disabled")
        self.btn_reveal.pack(side="bottom", anchor="w", padx=6, pady=(0, 6))
        self.detail = tk.Text(right, height=4, wrap="word", font=(self.font_name, 9))
        self.detail.pack(fill="both", expand=True, padx=6, pady=6)
        self.detail.configure(state="disabled")
        paned.add(right, weight=1)

    # ============ 状态 ============
    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _refresh_footer(self) -> None:
        count = self.model.selected_count()
        self.btn_clean.configure(state="normal" if count else "disabled")
        self.btn_preview.configure(state="normal" if count else "disabled")
        items = self.model.all_items()
        self.btn_export.configure(state="normal" if items else "disabled")
        safe_items = [i for i in items if plain.is_safe(i)]
        self.btn_pick_safe.configure(state="normal" if safe_items else "disabled")

        parts = [f"已勾选 {count} 项 / {human_size(self.model.selected_size())}"]
        if items:
            if self.var_simple.get():
                parts.append(f"可放心清 {len(safe_items)} 项 / {human_size(total_size_of(safe_items))}")
            else:
                parts.append(f"清单共 {len(items)} 项 / {human_size(total_size_of(items))}")
                report_only = [i for i in items if i.protected]
                if report_only:
                    parts.append(
                        f"其中仅报告 {len(report_only)} 项 / "
                        f"{human_size(total_size_of(report_only))}，工具不处理"
                    )
        self.stats_var.set("　|　".join(parts))

    # ============ 模式 ============
    def _update_banner(self) -> None:
        simple = bool(self.var_simple.get())
        text = (
            "● 简单模式：这里只显示「删了不会影响系统和你的文件」的东西，每一类都写清了删完会怎样。"
            "要清哪些仍然由你勾选、由你确认，程序不会自己动手。"
            if simple
            else "扫描是只读的；只有你勾选并二次确认的条目才会被处理。默认全部移入回收站，可还原。"
        )
        try:
            self.banner_label.configure(text=text)
            self.tree.heading("safety", text="风险" if simple else "级别")
            self.tree.heading("note", text="删了会怎样" if simple else "说明")
        except tk.TclError:
            pass

    def _on_mode_change(self) -> None:
        self._update_banner()
        self._populate()
        self._refresh_footer()
        self._set_status(
            "已切到简单模式：只显示零风险项。" if self.var_simple.get()
            else "已切到专家模式：显示全部条目、级别与原始说明。"
        )

    def _select_safe_items(self) -> None:
        picked = 0
        for item in self.model.all_items():
            if plain.is_safe(item) and self.model.set_selected(item.id, True):
                picked += 1
        self._populate()
        self._refresh_footer()
        self._set_status("已替你勾好；确认后点「清理所选…」。" if picked
                         else "当前清单里没有零风险项，先点「只读扫描」。")

    # ============ 扫描（ScanSession：可取消 + 进度） ============
    def _start_scan(self) -> None:
        """起一个 ScanSession；后台线程只 wait()，进度与收尾都在主线程轮询（契约 §3）。"""
        if self.busy:
            return
        ctx = ProbeContext(
            include_large=bool(self.var_big.get()),
            keep_recent_seconds=max(0, self._keep_minutes() * 60),
        )
        try:
            session = ScanSession(ctx)
            session.start()
        except Exception as exc:  # noqa: BLE001 —— 起不来就原地报错，别让界面卡在"扫描中"
            self._set_status(f"扫描启动失败：{type(exc).__name__}: {exc}")
            messagebox.showerror("扫描启动失败", f"{type(exc).__name__}: {exc}", parent=self)
            return

        self.scan_session = session
        self._cancel_requested = False
        self.busy = True
        self.progress.configure(maximum=1, value=0)
        self._set_scan_state(True)
        self._set_status("正在扫描（只读，不会动任何文件）…")
        # 后台线程不碰 Tk，只负责等会话结束；UI 靠 after 轮询 status()
        threading.Thread(target=session.wait, daemon=True).start()
        self._schedule_scan_poll()

    def _keep_minutes(self) -> int:
        try:
            return max(0, int(self.var_keep.get()))
        except (TypeError, ValueError):
            return 15

    def _set_scan_state(self, scanning: bool) -> None:
        """扫描按钮 / 取消按钮一起切，避免出现「能点取消但根本没在扫」。"""
        try:
            self.btn_scan.configure(state="disabled" if scanning else "normal",
                                    text="扫描中…" if scanning else "只读扫描")
            self.btn_cancel_scan.configure(state="normal" if scanning else "disabled",
                                           text="取消扫描")
        except tk.TclError:
            pass  # 窗口已销毁时不再折腾控件

    def _schedule_scan_poll(self) -> None:
        if self._scan_poll is None:
            self._scan_poll = self.after(SCAN_POLL_MS, self._poll_scan)

    def _poll_scan(self) -> None:
        """主线程定时读 ScanSession.status()：刷进度条，跑完就收尾。"""
        self._scan_poll = None
        session = self.scan_session
        if session is None:
            return
        try:
            status = session.status()
        except Exception as exc:  # noqa: BLE001
            self._finish_scan("error", {"error": f"{type(exc).__name__}: {exc}", "result": None})
            return
        state = str(status.get("state") or "error")
        done = int(status.get("done") or 0)
        total = int(status.get("total") or 0)
        label = str(status.get("label") or "")
        if total > 0:
            self.progress.configure(maximum=max(total, 1), value=min(done, total))
        if state == "running":
            prefix = "已请求取消，正在收尾" if self._cancel_requested else "正在扫描"
            self._set_status(f"{prefix} {label}（{done}/{total}）— 只读遍历中…")
            self._scan_poll = self.after(SCAN_POLL_MS, self._poll_scan)
            return
        self._finish_scan(state, status)

    def _finish_scan(self, state: str, status: dict) -> None:
        self.scan_session = None
        if self._scan_poll is not None:
            try:
                self.after_cancel(self._scan_poll)
            except (tk.TclError, ValueError):
                pass
            self._scan_poll = None
        self.busy = False
        self._cancel_requested = False
        self.progress.configure(value=0)
        self._set_scan_state(False)
        if state == "error":
            message = str(status.get("error") or "扫描失败")
            self._set_status("扫描出错：" + message)
            messagebox.showerror("扫描出错", message, parent=self)
            return
        report = status.get("result")
        if not isinstance(report, ScanReport):
            self._set_status("扫描已取消，结果不完整。" if state == "cancelled"
                             else "扫描没有返回结果。")
            return
        self._on_scan_done(report, cancelled=(state == "cancelled"))

    def _cancel_scan(self) -> None:
        """点「取消扫描」：只置取消开关，真正收尾仍走主线程轮询。"""
        session = self.scan_session
        if session is None or self._cancel_requested:
            return
        self._cancel_requested = True
        try:
            session.cancel()
        except Exception as exc:  # noqa: BLE001
            self._cancel_requested = False
            self._set_status(f"取消失败：{type(exc).__name__}: {exc}")
            return
        self.btn_cancel_scan.configure(state="disabled", text="正在取消…")
        self._set_status("正在取消扫描：等当前这一步读完就停，已扫到的部分会留下。")

    def _poll_queue(self) -> None:
        """清理是短任务，仍走队列；扫描已经改成 ScanSession 轮询。"""
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "clean_done":
                    self._on_clean_done(payload)
                elif kind == "clean_error":
                    self.busy = False
                    self.btn_clean.configure(state="normal", text="清理所选…")
                    self._set_status("清理出错：" + str(payload))
                    messagebox.showerror("清理出错", str(payload), parent=self)
        except queue.Empty:
            pass
        self.after(120, self._poll_queue)

    def _on_scan_done(self, report: ScanReport, cancelled: bool = False) -> None:
        self.busy = False
        self._set_scan_state(False)
        self.report = report
        self.model.load(report.items)
        self._populate()
        self._refresh_footer()

        if cancelled:
            self._set_status(
                f"扫描已取消，结果不完整：已扫到 {len(report.items)} 项 / "
                f"{human_size(report.total_size)}。只读扫描，未改动任何文件。")
        else:
            safe_items = [i for i in report.items if plain.is_safe(i)]
            if self.var_simple.get():
                self._set_status(
                    f"找到 {len(safe_items)} 项零风险垃圾（本次共 {len(report.items)} 项候选 / "
                    f"{human_size(report.total_size)}），点「帮我勾上全部零风险项」即可。")
            else:
                report_only = [i for i in report.items if i.protected]
                extra = ""
                if report_only:
                    extra = (f"；其中仅报告 {len(report_only)} 项 / "
                             f"{human_size(total_size_of(report_only))} 不可处理")
                self._set_status(
                    f"扫描完成（{report.finished_at - report.started_at:.1f}s）："
                    f"{len(report.items)} 项候选 / {human_size(report.total_size)}{extra}。"
                )
        if report.errors and not cancelled:
            detail = "\n".join(f"{e.label}: {e.error}" for e in report.errors)
            messagebox.showwarning("部分探针异常", detail, parent=self)

    # ============ 树 ============
    def _visible_items(self, items) -> List[JunkItem]:
        needle = self.filter_text.strip().lower()
        out: List[JunkItem] = []
        for item in items:
            if item is None:
                continue
            if self.var_simple.get() and not plain.in_simple_view(item):
                continue
            if needle and not (
                needle in item.path.lower()
                or needle in item.note.lower()
                or needle in item.category_label.lower()
                or needle in plain.what_is(item).lower()
            ):
                continue
            out.append(item)
        return out

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.item_nodes.clear()
        self.cat_nodes.clear()
        simple = bool(self.var_simple.get())

        for cat_id, label in self.model.categories():
            items = self._visible_items([self.model.get(i) for i in self.model.category_ids(cat_id)])
            if not items:
                continue
            items.sort(key=lambda i: (-i.size, i.path.lower()))
            tags = ["parent"]
            if simple:
                # 类别级 tier 取 catalog，不再"取组内第一条"（契约 §1）
                tier = catalog.tier(cat_id)
                tags.append("cat_safe" if tier == catalog.TIER_SAFE else "cat_rebuild")
            parent = self.tree.insert(
                "", "end", iid=f"cat::{cat_id}",
                text=self._cat_text(cat_id, label, len(items), total_size_of(items), simple),
                values=("", "", "", str(catalog.entry(cat_id)["what"]) if simple else ""),
                open=True, tags=tuple(tags),
            )
            self.cat_nodes[cat_id] = parent
            for item in items:
                item_tags = [item.safety]
                if item.protected:
                    item_tags.append("protected")
                node = self.tree.insert(
                    parent, "end", iid=item.id, text=self._item_text(item),
                    values=(human_size(item.size), self._safety_text(item),
                            self._state_text(item), self._note_text(item)),
                    tags=tuple(item_tags),
                )
                self.item_nodes[item.id] = node

        # 树被重建后原来的选中行没了，详情面板一并清掉，避免指向已经不在树上的条目
        self._set_detail_item(None)
        self._show_text("")

    def _cat_text(self, cat_id: str, label: str, count: int, size: int, simple: bool = False) -> str:
        mark = STATE_ICON[self.model.category_state(cat_id)]
        if simple:
            tier = catalog.tier(cat_id)      # 类别级 tier 的唯一来源（契约 §1）
            return f"{'●' if tier == catalog.TIER_SAFE else '○'} {mark} {label}　（{count} 项 · {human_size(size)}）"
        return f"{mark} {label}　（{count} 项 · {human_size(size)}）"

    def _safety_text(self, item: JunkItem) -> str:
        # 专家模式显示级别全称，文案取 catalog.SAFETY_LABEL，不在 UI 里另存一份
        return plain.label_of(item) if self.var_simple.get() else \
            catalog.SAFETY_LABEL.get(item.safety, item.safety)

    def _note_text(self, item: JunkItem) -> str:
        return plain.short_of(item) if self.var_simple.get() else (item.note or "")

    def _item_text(self, item: JunkItem) -> str:
        if item.protected:
            mark = "⊘"
        else:
            mark = STATE_ICON["all"] if self.model.is_selected(item.id) else STATE_ICON["none"]
        return f"{mark} {item.display_name}"

    def _state_text(self, item: JunkItem) -> str:
        if item.protected:
            return "仅报告"
        if item.locked:
            return "占用中"
        return "可清理"

    def _refresh_node(self, item_id: str) -> None:
        item = self.model.get(item_id)
        node = self.item_nodes.get(item_id)
        if not item or not node:
            return
        try:
            self.tree.item(node, text=self._item_text(item), values=(
                human_size(item.size), self._safety_text(item),
                self._state_text(item), self._note_text(item)))
        except tk.TclError:
            pass
        self._refresh_cat_node(item.category)

    def _refresh_cat_node(self, cat_id: str) -> None:
        node = self.cat_nodes.get(cat_id)
        if not node:
            return
        items = self._visible_items([self.model.get(i) for i in self.model.category_ids(cat_id)])
        try:
            self.tree.item(node, text=self._cat_text(
                cat_id, self.model.category_label(cat_id), len(items),
                total_size_of(items), self.var_simple.get()))
            if self.model.category_state(cat_id) == "all":
                self.tree.item(node, open=True)
        except tk.TclError:
            pass

    # ============ 交互 ============
    def _on_click(self, event) -> Optional[str]:
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        column = self.tree.identify_column(event.x)
        self.tree.selection_set(row)
        if column == "#0":
            self._toggle_row(row)
            return "break"
        return None

    def _on_space(self, _event) -> str:
        for row in self.tree.selection():
            self._toggle_row(row)
        return "break"

    def _toggle_row(self, row: str) -> None:
        if row.startswith("cat::"):
            cat_id = row[5:]
            self.model.toggle_category(cat_id)
            for item_id in self.model.category_ids(cat_id):
                self._refresh_node(item_id)
            self._refresh_cat_node(cat_id)
        else:
            item = self.model.get(row)
            if item is None:
                return
            if not item.selectable:
                self._set_status(f"该条目不可勾选：{item.protect_reason or '仅报告'}")
                return
            self.model.toggle(row)
            self._refresh_node(row)
        self._refresh_footer()

    def _clear_selection(self) -> None:
        self.model.clear()
        for item_id in list(self.item_nodes):
            self._refresh_node(item_id)
        self._refresh_footer()

    def _on_select(self, _event) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        row = selection[0]
        if row.startswith("cat::"):
            cat_id = row[5:]
            self._set_detail_item(None)      # 分类行没有 path，reveal 按钮跟着禁用
            self._show_text(f"分类：{self.model.category_label(cat_id)}\n\n"
                            f"包含 {len(self.model.category_ids(cat_id))} 个候选条目。\n"
                            "点击该行左侧方框可全选 / 全不选。")
            return
        item = self.model.get(row)
        if item:
            self._show_item(item)

    def _show_item(self, item: JunkItem) -> None:
        self._set_detail_item(item)
        lines = []
        if self.var_simple.get():
            lines += [f"【{plain.label_of(item)}】{plain.what_is(item)}", plain.impact_of(item), ""]
        lines += [
            item.category_label,
            "─" * 34,
            f"路径：{item.path}",
            f"大小：{human_size(item.size)}" + (f"（{item.files} 个文件）" if item.files > 1 else ""),
            f"级别：{catalog.SAFETY_LABEL.get(item.safety, item.safety)}",
            f"最后修改：{fmt_time(item.mtime)}",
            f"处理方式：{self._mode_text(item)}",
            f"当前状态：{self._state_detail(item)}",
        ]
        if item.parent:
            lines.append(f"父项：{item.parent}")
        if item.protect_code:
            lines.append(f"保护码：{item.protect_code}")
        if item.truncated:
            lines.append("提示：体积统计触发了上限，实际值可能更大。")
        if item.note:
            lines += ["", "说明：", item.note]
        self._show_text("\n".join(lines))

    def _mode_text(self, item: JunkItem) -> str:
        # 删除方式文案取 catalog.MODE_LABEL，界面只补"保留目录"这种执行细节
        label = catalog.MODE_LABEL.get(item.delete_mode, item.delete_mode)
        if item.delete_mode == "truncate":
            label += "（保留目录）"
        if item.protected and item.delete_mode != "manual":
            return "仅报告，不代劳"
        return label

    def _state_detail(self, item: JunkItem) -> str:
        """详情里的当前状态。保护原因后面括号带上 code，方便和日志/接口对账。"""
        if item.protected:
            reason = item.protect_reason or "受保护"
            code = (item.protect_code or "").strip()
            return f"受保护 · {reason}" + (f"（{code}）" if code else "")
        if item.locked:
            return "被占用，执行时会跳过"
        return "可清理"

    def _set_detail_item(self, item: Optional[JunkItem]) -> None:
        self.detail_item = item
        try:
            self.btn_reveal.configure(state="normal" if item is not None and item.path else "disabled")
        except tk.TclError:
            pass

    def _reveal_current(self) -> None:
        """在资源管理器里定位详情面板这一条。只读 self.detail_item.path，不接任何输入。"""
        item = self.detail_item
        if item is None or not item.path:
            return
        path = os.path.normpath(item.path)
        if os.path.exists(path):
            args = ["explorer", "/select,", path]
        else:
            parent = os.path.dirname(path)
            if not parent or not os.path.isdir(parent):
                self._set_status(f"路径已不存在，无法定位：{item.path}")
                return
            args = ["explorer", parent]
        try:
            subprocess.Popen(args, close_fds=True)
            self._set_status(f"已在资源管理器中定位：{path}")
        except OSError as exc:
            self._set_status(f"打开资源管理器失败：{type(exc).__name__}: {exc}")

    def _show_text(self, text: str) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def _on_filter_change(self, _event) -> None:
        self.filter_text = self.var_filter.get()
        if self.report:
            self._populate()

    # ============ 预览 / 清理 ============
    def _refused_line(self, report: ExecuteReport) -> str:
        """拒绝项按 code 归堆，带出最常见的那一条原因（契约 §4 / §5）。"""
        refused = report.refused
        if not refused:
            return "拒绝 0 项"
        counter = Counter((a.code or "UNKNOWN") for a in refused)
        code, count = counter.most_common(1)[0]
        sample = next(a for a in refused if (a.code or "UNKNOWN") == code)
        reason = (sample.error or "").strip()
        if len(reason) > 60:
            reason = reason[:59] + "…"
        detail = f"{reason}（{code}，{count} 项）" if reason else f"（{code}，{count} 项）"
        return f"拒绝 {len(refused)} 项，最常见的原因：{detail}"

    @staticmethod
    def _action_lines(report: ExecuteReport) -> List[Tuple[str, str]]:
        """逐条结果：failed 红、refused 灰、skipped 中性，另外把 ActionResult.code 一起显示。"""
        out: List[Tuple[str, str]] = []
        for action in report.actions:
            if action.status == "failed":
                tag = "failed"
            elif action.status == "refused":
                tag = "refused"
            elif action.status == "skipped":
                tag = "skipped"
            else:
                tag = ""
            head = f"[{action.status}] {human_size(action.size):>9}  {action.path}"
            if action.code:
                head += f"　（{action.code}）"
            out.append((head, tag))
            if action.error:
                out.append((f"          → {action.error}", tag))
        return out

    def _ledger_lines(self, report: ExecuteReport) -> List[Tuple[str, str]]:
        """失败 / 拒绝 / 跳过三行——预览和结果对话框共用同一套口径（契约 §4）。"""
        counts = report.counts()
        return [
            (f"失败 {counts['failed']} 项", "failed" if counts["failed"] else ""),
            (f"拒绝 {counts['refused']} 项" if not counts["refused"] else self._refused_line(report),
             "refused" if counts["refused"] else ""),
            (f"跳过 {counts['skipped']} 项", "skipped" if counts["skipped"] else ""),
        ]

    def _preview(self) -> None:
        items = self.model.selected_items()
        if not items:
            return
        report = execute(items, options=ExecuteOptions(
            dry_run=True, allow_direct_delete=bool(self.var_direct.get()),
            keep_recent_seconds=self._keep_minutes() * 60))
        counts = report.counts()
        total = sum(a.size for a in report.planned)
        lines: List[Tuple[str, str]] = [
            ("DRY-RUN 预演 —— 不会移动或删除任何文件", "head"),
            ("=" * 60, ""),
            (f"将处理 {counts['planned']} 项，预计 {human_size(total)}", ""),
        ]
        lines += self._ledger_lines(report)
        lines += [("", "")]
        lines += self._action_lines(report)
        TextDialog(self, "预览结果（未执行）", lines)

    def _clean(self) -> None:
        if self.busy:
            return
        items = self.model.selected_items()
        if not items:
            messagebox.showinfo("没有选择", "你还没有勾选任何条目，本次不会处理任何东西。", parent=self)
            return
        direct = bool(self.var_direct.get())
        dialog = ConfirmDialog(self, items, direct, f"保留最近 {self._keep_minutes()} 分钟内修改的文件。")
        self.wait_window(dialog)
        if not dialog.result:
            self._set_status("已取消，磁盘上什么都没变。")
            return

        options = ExecuteOptions(dry_run=False, allow_direct_delete=direct,
                                 keep_recent_seconds=self._keep_minutes() * 60)
        journal = self._open_journal()   # 失败返回 None：不记账也要把清理跑完

        self.busy = True
        self.btn_clean.configure(state="disabled", text="处理中…")
        if journal is None:
            self._set_status(f"正在处理 {len(items)} 项（审计库不可用，本次不记账）…")
        else:
            self._set_status(f"正在处理 {len(items)} 项…")

        def worker() -> None:
            try:
                self.queue.put(("clean_done", execute(items, options=options, journal=journal)))
            except Exception as exc:
                self.queue.put(("clean_error", f"{type(exc).__name__}: {exc}"))

        threading.Thread(target=worker, daemon=True).start()

    def _open_journal(self) -> Optional[Journal]:
        """建审计库。失败只说明情况、恢复界面，返回 None——记账失败不许阻断清理。"""
        try:
            paths.ensure_data_dir()      # 幂等；顺带完成旧 journal.db 的一次性迁移
            journal = Journal(paths.DB_PATH)
        except Exception as exc:  # noqa: BLE001 —— LocalAppData 只读、磁盘满都算
            # 万一此前已经进了"处理中"，这里强制复原，别把 busy 卡在 True
            self.busy = False
            self.btn_clean.configure(state="normal", text="清理所选…")
            self._journal_note = f"审计库不可用（{type(exc).__name__}），本次未记账"
            self._set_status(f"审计库不可用：{type(exc).__name__}，本次清理不记账，但会照常执行。")
            messagebox.showerror(
                "审计库不可用",
                "审计日志打不开，本次清理不会写入审计记录；清理本身照常执行。\n"
                f"{type(exc).__name__}: {exc}",
                parent=self)
            return None
        self._journal_note = ""
        return journal

    def _on_clean_done(self, report: ExecuteReport) -> None:
        self.busy = False
        self.btn_clean.configure(state="normal", text="清理所选…")
        counts = report.counts()
        removed = report.deleted
        self.model.remove([a.item_id for a in removed])
        self._populate()
        self._refresh_footer()

        lines: List[Tuple[str, str]] = [
            ("处理完成", "head"),
            ("=" * 60, ""),
            (f"成功 {counts['deleted']} 项，释放 {human_size(report.freed_bytes)}", ""),
        ]
        lines += self._ledger_lines(report)
        lines += [(self._journal_note or f"审计日志：{paths.DB_PATH}", ""), ("", "")]
        lines += self._action_lines(report)
        TextDialog(self, "清理结果", lines)
        self._set_status(
            f"处理完成：成功 {counts['deleted']} 项 / 释放 {human_size(report.freed_bytes)}；"
            f"失败 {counts['failed']} 项；拒绝 {counts['refused']} 项；跳过 {counts['skipped']} 项")

    def _export(self) -> None:
        items = self.model.all_items()
        if not items:
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="导出清单", defaultextension=".json",
            initialfile="junk-list.json", filetypes=[("JSON", "*.json")])
        if not path:
            return
        data = {
            "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "selected": self.model.selected_ids(),
            "items": [i.to_dict() for i in items],
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        self._set_status(f"已导出 {len(items)} 条清单到 {path}")


def main() -> None:
    App().mainloop()
