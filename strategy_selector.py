"""One checkbox selector shared by historical and live paper panels."""
import re
import tkinter as tk
from tkinter import ttk


def strategy_group(profile):
    explicit = profile.get('series')
    if explicit:
        return str(explicit)
    name = str(profile['name'])
    match = re.match(r'([A-Z]+)', name.upper())
    return match.group(1) if match else '其他'


def strategy_category(profile):
    if profile.get('category'):
        return str(profile['category'])
    name = str(profile['name'])
    if any(key in name for key in ('LGBM', '定价', '套利', '概率')):
        return '定价/现货'
    if any(key in name for key in ('剥头皮', '盘口', '耗竭', '高频')):
        return '盘口/短线'
    if '反转' in name or '回归' in name:
        return '反转/回归'
    if any(key in name for key in ('稳定', '稳态', '趋势', '突破')):
        return '趋势/路径'
    return '其他'


def strategy_sort_key(profile):
    return [int(part) if part.isdigit() else part.casefold()
            for part in re.split(r'(\d+)', str(profile['name']))]


class StrategySelector:
    """Variables belong to the caller; filters never change their values."""
    def __init__(self, parent, profiles, variables, on_change=None,
                 title='选择策略', on_close=None, editable=True):
        self.profiles = sorted(list(profiles), key=strategy_sort_key)
        self.variables = variables
        self.on_change, self.on_close = on_change, on_close
        self.editable = editable
        self.series, self.category = '全部', '全部'
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        owner = parent.winfo_toplevel()
        self.window.transient(owner)

        sw = self.window.winfo_screenwidth()
        sh = self.window.winfo_screenheight()
        w = min(960, max(720, sw - 120))
        h = min(760, max(540, sh - 120))
        self.window.minsize(680, 480)
        try:
            ox = owner.winfo_rootx() + (owner.winfo_width() - w) // 2
            oy = owner.winfo_rooty() + (owner.winfo_height() - h) // 2
        except tk.TclError:
            ox, oy = (sw - w) // 2, (sh - h) // 2
        x = max(20, min(max(20, sw - w - 20), ox))
        y = max(20, min(max(20, sh - h - 40), oy))
        self.window.geometry(f'{w}x{h}+{x}+{y}')

        from quant_ui import banner
        banner(self.window, title)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(self.window)
        style.configure('StrategyFilter.TButton', padding=(10, 7))
        style.map('StrategyFilter.TButton',
                  background=[('pressed', '#2563eb')],
                  foreground=[('pressed', '#ffffff')])

        intro = '先按字母或类型筛选，再逐个勾选或“全选当前”；切换筛选会保留已勾选项。'
        if not editable:
            intro = '当前会话的策略已锁定；结束本次模拟后可重新勾选。'
        ttk.Label(self.window, text=intro, padding=(16, 10)).pack(side='top', fill='x')

        # Bounded scrollable filter area so many series/categories never starve list or footer.
        self._filter_outer = ttk.Frame(self.window, padding=(12, 0, 12, 6))
        self._filter_outer.pack(side='top', fill='x')
        self._filter_canvas = tk.Canvas(
            self._filter_outer, bg='#091828', highlightthickness=0, bd=0,
            height=120, takefocus=False)
        self._filter_scroll = ttk.Scrollbar(
            self._filter_outer, orient='vertical', command=self._filter_canvas.yview)
        self._filter_canvas.configure(yscrollcommand=self._filter_scroll.set)
        self._filter_canvas.pack(side='left', fill='x', expand=True)
        self._filter_inner = ttk.Frame(self._filter_canvas)
        self._filter_inner_id = self._filter_canvas.create_window(
            (0, 0), window=self._filter_inner, anchor='nw')
        self.series_bar = ttk.Frame(self._filter_inner, padding=(0, 0, 0, 3))
        self.series_bar.pack(fill='x')
        self.category_bar = ttk.Frame(self._filter_inner, padding=(0, 0, 0, 2))
        self.category_bar.pack(fill='x')
        self._filter_inner.bind('<Configure>', lambda _: self._sync_filter_height())
        self._filter_canvas.bind('<Configure>', self._on_filter_canvas_resize)
        self._filter_canvas.bind('<MouseWheel>', self._filter_wheel)
        self._filter_inner.bind('<MouseWheel>', self._filter_wheel)
        self._filter_scrollable = False

        self.search = tk.StringVar(master=self.window)
        search_bar = ttk.Frame(self.window, padding=(16, 2, 16, 8))
        search_bar.pack(side='top', fill='x')
        ttk.Label(search_bar, text='搜索：').pack(side='left')
        ttk.Entry(search_bar, textvariable=self.search).pack(side='left', fill='x', expand=True)
        self.search.trace_add('write', lambda *_: self.render_rows())

        # Pin footer & divider to the bottom FIRST so the Done button is never pushed off-screen.
        footer = ttk.Frame(self.window, padding=(14, 10))
        footer.pack(side='bottom', fill='x')
        tk.Frame(self.window, bg='#2b4a68', height=1).pack(side='bottom', fill='x')
        for label, command in (
                ('全选当前', lambda: self.set_visible(True)),
                ('取消当前', lambda: self.set_visible(False)),
                ('清空全部', self.clear_all)):
            button = ttk.Button(footer, text=label, command=command)
            button.pack(side='left', padx=(0, 8))
            if not editable:
                button.state(['disabled'])
        done_style = 'Accent.TButton' if 'Accent.TButton' in style.element_names() or style.lookup('Accent.TButton', 'background') else 'TButton'
        ttk.Button(footer, text='完成', command=self.close, style=done_style).pack(side='right')
        self.count_text = tk.StringVar(master=self.window)
        ttk.Label(footer, textvariable=self.count_text).pack(side='right', padx=12)

        box = ttk.Frame(self.window, padding=(14, 0, 14, 8))
        box.pack(side='top', fill='both', expand=True)
        self.canvas = tk.Canvas(box, bg='#091828', highlightthickness=1,
                                highlightbackground='#2b4a68', height=1, takefocus=False)
        scroll = ttk.Scrollbar(box, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.body = ttk.Frame(self.canvas, padding=(10, 6))
        self._checks = {}
        self._empty = ttk.Label(self.body, text='当前筛选下没有策略', padding=16)
        self.body_id = self.canvas.create_window((0, 0), window=self.body, anchor='nw')
        self.body.bind('<Configure>', lambda _: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfigure(self.body_id, width=e.width))
        self.canvas.bind('<MouseWheel>', self._wheel)
        self.body.bind('<MouseWheel>', self._wheel)
        self.window.bind('<Configure>', self._on_window_resize, add='+')

        self.render_filters()
        self.render_rows()
        self.window.after_idle(self._sync_filter_height)

    def exists(self):
        return bool(self.window.winfo_exists())

    def lift(self):
        self.window.lift()
        self.window.focus_set()

    def _on_filter_canvas_resize(self, event):
        self._filter_canvas.itemconfigure(self._filter_inner_id, width=event.width)

    def _on_window_resize(self, event):
        if event.widget is self.window:
            self._sync_filter_height()

    def _sync_filter_height(self):
        if not self.exists():
            return
        self._filter_inner.update_idletasks()
        req_h = max(1, self._filter_inner.winfo_reqheight())
        win_h = self.window.winfo_height()
        if win_h <= 1:
            win_h = int(self.window.geometry().split('+')[0].split('x')[1])
        max_h = max(110, min(230, int(win_h * 0.34)))
        target_h = min(req_h, max_h)
        if int(float(self._filter_canvas.cget('height'))) != target_h:
            self._filter_canvas.configure(height=target_h)
        self._filter_canvas.configure(scrollregion=(0, 0, max(1, self._filter_inner.winfo_reqwidth()), req_h))
        need_scroll = req_h > max_h
        self._filter_scrollable = need_scroll
        if need_scroll:
            if not self._filter_scroll.winfo_manager():
                self._filter_scroll.pack(side='right', fill='y', before=self._filter_canvas)
        else:
            if self._filter_scroll.winfo_manager():
                self._filter_scroll.pack_forget()
            self._filter_canvas.yview_moveto(0)

    def _filter_wheel(self, event):
        if self._filter_scrollable and event.delta:
            self._filter_canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')
            return 'break'
        return None

    def _wheel(self, event):
        if event.delta:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, 'units')
        return 'break'

    def visible_profiles(self):
        query = self.search.get().strip().casefold()
        return [p for p in self.profiles
                if (self.series == '全部' or strategy_group(p) == self.series)
                and (self.category == '全部' or strategy_category(p) == self.category)
                and (not query or query in str(p['name']).casefold())]

    def render_filters(self):
        for bar, label, values, current, setter, key_fn, cols in (
                (self.series_bar, '按字母：', sorted({strategy_group(p) for p in self.profiles}),
                 self.series, self.set_series, strategy_group, 9),
                (self.category_bar, '按类型：', sorted({strategy_category(p) for p in self.profiles}),
                 self.category, self.set_category, strategy_category, 6)):
            for child in bar.winfo_children():
                child.destroy()
            lbl = ttk.Label(bar, text=label)
            lbl.grid(row=0, column=0, sticky='w', padx=4, pady=2)
            lbl.bind('<MouseWheel>', self._filter_wheel)
            for col in range(1, cols + 1):
                bar.columnconfigure(col, weight=1, uniform=f'flt_{cols}')
            for index, value in enumerate(['全部'] + values):
                count = sum(value == '全部' or key_fn(p) == value for p in self.profiles)
                button = tk.Button(bar, text=f'{value}({count})', relief='flat', borderwidth=0,
                                   padx=6, pady=4, cursor='hand2',
                                   font=('Microsoft YaHei UI', 9),
                                   bg='#2563eb' if value == current else '#112941',
                                   fg='white' if value == current else '#cde2fa',
                                   command=lambda v=value, fn=setter: fn(v))
                button.grid(row=index // cols, column=1 + index % cols, sticky='ew', padx=2, pady=2)
                button.bind('<MouseWheel>', self._filter_wheel)
        self._sync_filter_height()

    def set_series(self, value):
        self.series = value
        self.render_filters()
        self.render_rows()

    def set_category(self, value):
        self.category = value
        self.render_filters()
        self.render_rows()

    def render_rows(self):
        for widget in self.body.pack_slaves():
            widget.pack_forget()
        self.visible = self.visible_profiles()
        for p in self.visible:
            name = p['name']
            if name not in self.variables:
                continue
            if name not in self._checks:
                row = ttk.Checkbutton(self.body,
                    text=f"[{strategy_group(p)}系列 · {strategy_category(p)}]  {name}",
                    variable=self.variables[name], command=lambda n=name: self.changed(n), padding=(3, 6))
                row.bind('<MouseWheel>', self._wheel)
                if not self.editable:
                    row.state(['disabled'])
                self._checks[name] = row
            self._checks[name].pack(anchor='w', fill='x')
        if not self.visible:
            self._empty.pack(anchor='w')
        self.canvas.yview_moveto(0)
        self.update_count()

    def update_count(self):
        selected = sum(bool(v.get()) for v in self.variables.values())
        self.count_text.set(f'显示 {len(self.visible)}/{len(self.profiles)} · 已勾选 {selected}/{len(self.variables)}')

    def changed(self, name=None):
        self.update_count()
        if self.on_change:
            self.on_change(name)

    def set_visible(self, value):
        if not self.editable:
            return
        for p in self.visible:
            self.variables[p['name']].set(bool(value))
        self.changed()

    def clear_all(self):
        if not self.editable:
            return
        for variable in self.variables.values():
            variable.set(False)
        self.changed()

    def replace_profiles(self, profiles, variables):
        for row in self._checks.values():
            row.destroy()
        self._checks.clear()
        self.profiles = sorted(list(profiles), key=strategy_sort_key)
        self.variables = variables
        if self.series not in {strategy_group(p) for p in self.profiles}:
            self.series = '全部'
        if self.category not in {strategy_category(p) for p in self.profiles}:
            self.category = '全部'
        self.render_filters()
        self.render_rows()

    def close(self):
        if self.exists():
            self.window.destroy()
        if self.on_close:
            self.on_close()
