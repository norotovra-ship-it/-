#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
VoxelEditor — простой воксельный редактор на Python.

Умеет:
  * открывать и сохранять модели MagicaVoxel (.vox) — настоящий бинарный формат;
  * открывать и сохранять простой текстовый формат (.txt) со слоями;
  * редактировать модель по слоям: кисть, ластик, заливка;
  * палитру цветов, отмену действий (Ctrl+Z), живой 3D-предпросмотр;
  * сохранять 3D-вид в PNG.

Запуск:
    python voxel_editor.py              — пустая модель 16x16x16
    python voxel_editor.py model.vox    — сразу открыть файл
    python voxel_editor.py convert in.vox out.txt  — конвертация без окна
    python voxel_editor.py render in.vox картинка.png — картинка без окна

Нужны: numpy, matplotlib (для окна — ещё tkinter, он входит в обычный Python).
"""

import struct
import os
import sys

try:
    import numpy as np
except ImportError:
    np = None

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, simpledialog, ttk
    TK_OK = True
except ImportError:
    tk = None
    TK_OK = False


# ----------------------------------------------------------------------
# Палитра по умолчанию (16 цветов, расширяется до 256)
# ----------------------------------------------------------------------

DEFAULT_PALETTE = [
    (232, 232, 232),  # 0 белый
    (228, 26, 28),    # 1 красный
    (255, 127, 0),    # 2 оранжевый
    (255, 221, 0),    # 3 жёлтый
    (77, 175, 74),    # 4 зелёный
    (55, 126, 184),   # 5 синий
    (152, 78, 163),   # 6 фиолетовый
    (0, 188, 188),    # 7 бирюзовый
    (153, 153, 153),  # 8 серый
    (120, 75, 40),    # 9 коричневый
    (30, 30, 30),     # 10 чёрный
    (255, 170, 200),  # 11 розовый
    (0, 150, 136),    # 12 морской
    (69, 90, 100),    # 13 серо-синий
    (230, 74, 25),    # 14 тёмно-оранжевый
    (63, 81, 181),    # 15 индиго
]

# Порядок символов = индекс цвета. Первые 16 — совместимы со старым
# шестнадцатеричным вариантом формата.
SYMBOLS = "0123456789ABCDEF" "GHIJKLMNOPQRSTUVWXYZ" \
          "ghijklmnopqrstuvwxyz" "+*~$@%&="


def full_palette(palette=None):
    """Дополняет палитру до 256 оттенков серого."""
    pal = list(palette) if palette else list(DEFAULT_PALETTE)
    while len(pal) < 256:
        pal.append((204, 204, 204))
    return pal[:256]


# ----------------------------------------------------------------------
# Формат MagicaVoxel (.vox) — минимальная, но честная реализация
# ----------------------------------------------------------------------

def read_vox(path):
    """Возвращает (size, palette, voxels). voxels: {(x,y,z): индекс_палитры}"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"VOX ":
        raise ValueError("Это не файл MagicaVoxel (.vox)")
    pos = 8
    size, raw_voxels, raw_palette = None, [], None
    while pos + 12 <= len(data):
        cid, clen, cchild = struct.unpack("<4sII", data[pos:pos + 12])
        pos += 12
        content = data[pos:pos + clen]
        pos += clen
        if cid == b"MAIN":
            continue  # дочерние блоки MAIN идут следом как отдельные чанки
        pos += cchild
        if cid == b"SIZE" and len(content) >= 12:
            size = struct.unpack("<3I", content[:12])
        elif cid == b"XYZI" and len(content) >= 4:
            n = struct.unpack("<I", content[:4])[0]
            for i in range(min(n, (len(content) - 4) // 4)):
                raw_voxels.append(tuple(content[4 + 4 * i:8 + 4 * i]))
        elif cid == b"RGBA" and len(content) >= 1024:
            raw_palette = [tuple(content[4 * i:4 * i + 3]) for i in range(256)]
    if size is None:
        raise ValueError("В файле нет блока SIZE")
    palette = raw_palette if raw_palette else full_palette()
    voxels = {}
    for x, y, z, c in raw_voxels:
        if c > 0:
            voxels[(x, y, z)] = (c - 1) % 256
    return size, palette, voxels


def save_vox(path, size, palette, voxels):
    """Записывает модель в .vox (версия 150, понятна MagicaVoxel)."""
    sx, sy, sz = size
    size_chunk = b"SIZE" + struct.pack("<II", 12, 0) + struct.pack("<3I", sx, sy, sz)
    body = bytearray(struct.pack("<I", len(voxels)))
    for (x, y, z), idx in sorted(voxels.items()):
        body.extend(bytes((x, y, z, min(idx, 254) + 1)))
    xyzi_chunk = b"XYZI" + struct.pack("<II", len(body), 0) + bytes(body)
    rgba = bytearray()
    pal = full_palette(palette)
    for i in range(256):
        r, g, b = pal[i]
        rgba.extend(bytes((r, g, b, 255)))
    rgba_chunk = b"RGBA" + struct.pack("<II", len(rgba), 0) + bytes(rgba)
    children = size_chunk + xyzi_chunk + rgba_chunk
    out = (b"VOX " + struct.pack("<I", 150)
           + b"MAIN" + struct.pack("<II", 0, len(children)) + children)
    with open(path, "wb") as f:
        f.write(out)


# ----------------------------------------------------------------------
# Простой текстовый формат (.txt): заголовок VOXELTXT, затем слои
# снизу вверх, разделённые пустой строкой. '.' — пусто, символ —
# индекс цвета: символ под номером-индексом в строке SYMBOLS
# (цифры, латинские буквы в двух регистрах и знаки — 64 цвета).
# ----------------------------------------------------------------------

def read_txt(path):
    with open(path, encoding="utf-8") as f:
        lines = [ln.rstrip("\n").rstrip("\r") for ln in f]
    header_idx = None
    for i, ln in enumerate(lines):
        if ln.strip().upper().startswith("VOXELTXT"):
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("Нет заголовка VOXELTXT x y z")
    sx, sy, sz = (int(v) for v in lines[header_idx].split()[1:4])
    groups, current = [], []
    for ln in lines[header_idx + 1:]:
        if ln.strip() == "":
            if current:
                groups.append(current)
                current = []
        else:
            current.append(ln)
    if current:
        groups.append(current)
    voxels, palette = {}, full_palette()
    for z, block in enumerate(groups):
        if z >= sz:
            break
        for row, line in enumerate(block):
            y = row
            if y >= sy:
                break
            for x, ch in enumerate(line.strip()):
                if x >= sx:
                    break
                if ch == "." or ch == " ":
                    continue
                if ch in SYMBOLS:
                    voxels[(x, y, z)] = SYMBOLS.find(ch)
    return (sx, sy, sz), palette, voxels


def save_txt(path, size, palette, voxels):
    sx, sy, sz = size
    out = ["VOXELTXT %d %d %d" % size]
    for z in range(sz):
        out.append("")
        for y in range(sy):
            row = "".join(
                SYMBOLS[min(voxels[(x, y, z)], len(SYMBOLS) - 1)]
                if (x, y, z) in voxels else "."
                for x in range(sx)
            )
            out.append(row)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


# ----------------------------------------------------------------------
# Отрисовка 3D-модели (используется и окном, и сохранением PNG)
# ----------------------------------------------------------------------

def draw_model(ax, voxels, size, palette):
    import matplotlib.colors as mcolors
    sx, sy, sz = size
    ax.clear()
    ax.set_box_aspect((sx, sy, sz))
    if np is not None and voxels:
        grid = np.zeros((sx, sy, sz), dtype=bool)
        colors = np.zeros((sx, sy, sz, 4))
        for (x, y, z), idx in voxels.items():
            if 0 <= x < sx and 0 <= y < sy and 0 <= z < sz:
                grid[x, y, z] = True
                r, g, b = palette[idx % len(palette)]
                colors[x, y, z] = (r / 255, g / 255, b / 255, 1.0)
        if grid.any():
            ax.voxels(grid, facecolors=colors, edgecolors="#222222", linewidth=0.25)
    else:
        ax.text(0.5, 0.5, 0.5, "пусто", ha="center", va="center")
    ax.set_xlim(-0.5, sx - 0.5)
    ax.set_ylim(-0.5, sy - 0.5)
    ax.set_zlim(-0.5, sz - 0.5)
    ax.set_xlabel("X")
    ax.set_ylabel("Y")
    ax.set_zlabel("Z (слои)")
    ax.view_init(elev=25, azim=-55)
    ax.set_title("3D-предпросмотр")


# ----------------------------------------------------------------------
# Графический интерфейс
# ----------------------------------------------------------------------

if TK_OK:

    class LayerCanvas(tk.Frame):
        """Редактор одного слоя: 2D-сетка, как в пиксельном редакторе."""

        def __init__(self, master, app, **kw):
            super().__init__(master, **kw)
            self.app = app
            self.cell = 24
            self.canvas = tk.Canvas(self, width=480, height=480, bg="#1e1e1e",
                                    highlightthickness=0)
            hbar = tk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
            vbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
            self.canvas.configure(xscrollcommand=hbar.set, yscrollcommand=vbar.set)
            self.canvas.grid(row=0, column=0, sticky="nsew")
            vbar.grid(row=0, column=1, sticky="ns")
            hbar.grid(row=1, column=0, sticky="ew")
            self.rowconfigure(0, weight=1)
            self.columnconfigure(0, weight=1)
            self.canvas.bind("<Button-1>", self.on_press)
            self.canvas.bind("<B1-Motion>", self.on_drag)
            self.canvas.bind("<ButtonRelease-1>", self.on_release)
            self.canvas.bind("<Button-3>", self.on_right)
            self.canvas.bind("<B3-Motion>", self.on_right)
            self._stroked = False

        # --- координаты ---

        def cell_from_event(self, event):
            sx, sy, sz = self.app.size
            cx = self.canvas.canvasx(event.x) // self.cell
            cy = (sy - 1) - self.canvas.canvasy(event.y) // self.cell
            return int(cx), int(cy)

        # --- события мыши ---

        def on_press(self, event):
            if not self.app.editable():
                return
            self.app.push_undo()
            self._stroked = True
            self.apply_tool(event)

        def on_drag(self, event):
            if self._stroked:
                self.apply_tool(event)

        def on_release(self, event):
            self._stroked = False

        def on_right(self, event):
            if not self.app.editable():
                return
            if not self._stroked:
                self.app.push_undo()
                self._stroked = True
            self.erase(event)

        def apply_tool(self, event):
            x, y = self.cell_from_event(event)
            self.app.apply_tool(x, y)

        def erase(self, event):
            x, y = self.cell_from_event(event)
            self.app.apply_tool(x, y, force_eraser=True)

        # --- отрисовка ---

        def redraw(self):
            sx, sy, sz = self.app.size
            z = self.app.layer
            voxels, palette = self.app.voxels, self.app.palette
            c = self.cell
            self.canvas.delete("all")
            self.canvas.configure(scrollregion=(0, 0, sx * c, sy * c))
            # призраки: где есть воксели на других слоях
            other = {(x, y) for (x, y, zz) in voxels if zz != z}
            for (x, y) in other:
                px, py = x * c, (sy - 1 - y) * c
                self.canvas.create_rectangle(px + 1, py + 1, px + c - 1, py + c - 1,
                                             outline="#6a6a6a")
            # сетка
            for i in range(sx + 1):
                self.canvas.create_line(i * c, 0, i * c, sy * c, fill="#3a3a3a")
            for j in range(sy + 1):
                self.canvas.create_line(0, j * c, sx * c, j * c, fill="#3a3a3a")
            # воксели текущего слоя
            for (x, y, zz), idx in voxels.items():
                if zz != z or not (0 <= x < sx and 0 <= y < sy):
                    continue
                r, g, b = palette[idx % len(palette)]
                px, py = x * c, (sy - 1 - y) * c
                col = "#%02x%02x%02x" % (r, g, b)
                self.canvas.create_rectangle(px + 1, py + 1, px + c - 1, py + c - 1,
                                             fill=col, outline="#111111")

    class VoxelEditorApp:
        def __init__(self, root, filepath=None):
            self.root = root
            root.title("Воксельный редактор")
            self.size = (16, 16, 16)
            self.palette = full_palette()
            self.voxels = {}
            self.layer = 8
            self.color_idx = 1
            self.tool = tk.StringVar(value="brush")
            self.undo_stack = []
            self._dirty3d = False
            self._build_menu()
            self._build_ui()
            if filepath:
                try:
                    self.open_file(filepath)
                except Exception as e:
                    messagebox.showerror("Ошибка", str(e))
            self.redraw_all()
            root.bind("<Control-z>", lambda e: self.undo())
            root.bind("<Control-s>", lambda e: self.save_file())
            root.bind("<Control-o>", lambda e: self.open_dialog())
            root.bind("<Control-n>", lambda e: self.new_model())
            root.bind("<Prior>", lambda e: self.set_layer(self.layer + 1))
            root.bind("<Next>", lambda e: self.set_layer(self.layer - 1))
            for i in range(1, 10):
                root.bind(str(i), lambda e, i=i: self.pick_color(int(e.char) - 1))

        # --- меню и интерфейс ---

        def _build_menu(self):
            m = tk.Menu(self.root)
            fm = tk.Menu(m, tearoff=0)
            fm.add_command(label="Новый", command=self.new_model)
            fm.add_command(label="Открыть…", command=self.open_dialog)
            fm.add_command(label="Сохранить", command=self.save_file)
            fm.add_command(label="Сохранить как…", command=self.save_as)
            fm.add_separator()
            fm.add_command(label="Выход", command=self.root.destroy)
            m.add_cascade(label="Файл", menu=fm)
            em = tk.Menu(m, tearoff=0)
            em.add_command(label="Отменить (Ctrl+Z)", command=self.undo)
            m.add_cascade(label="Правка", menu=em)
            self.root.config(menu=m)

        def _build_ui(self):
            top = tk.Frame(self.root, bd=1, relief="raised")
            top.pack(side="top", fill="x")
            for text, val in (("Кисть", "brush"), ("Ластик", "eraser"),
                              ("Заливка", "fill")):
                tk.Radiobutton(top, text=text, variable=self.tool, value=val)\
                    .pack(side="left", padx=4)
            tk.Frame(top, width=12).pack(side="left")
            self.swatches = []
            for i in range(16):
                r, g, b = self.palette[i]
                col = "#%02x%02x%02x" % (r, g, b)
                sw = tk.Canvas(top, width=18, height=18, bg=col,
                               highlightthickness=1, highlightbackground="#000")
                sw.pack(side="left", padx=1, pady=2)
                sw.bind("<Button-1>", lambda e, i=i: self.pick_color(i))
                self.swatches.append(sw)
            tk.Frame(top, width=12).pack(side="left")
            tk.Button(top, text="Отменить", command=self.undo).pack(side="left", padx=3)
            tk.Button(top, text="Снимок PNG", command=self.save_png).pack(side="left", padx=3)

            main = tk.Frame(self.root)
            main.pack(side="top", fill="both", expand=True)
            self.layer_canvas = LayerCanvas(main, self)
            self.layer_canvas.pack(side="left", fill="both", expand=True)

            import matplotlib
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
            from matplotlib.figure import Figure
            self.fig = Figure(figsize=(4.4, 4.4), dpi=100)
            self.ax = self.fig.add_subplot(111, projection="3d")
            self.mpl = FigureCanvasTkAgg(self.fig, master=main)
            self.mpl.get_tk_widget().pack(side="right", fill="both", expand=True)

            bottom = tk.Frame(self.root)
            bottom.pack(side="bottom", fill="x")
            tk.Label(bottom, text="Слой Z:").pack(side="left", padx=6)
            self.layer_scale = tk.Scale(bottom, from_=0, to=self.size[2] - 1,
                                        orient="horizontal", command=self.on_layer)
            self.layer_scale.set(self.layer)
            self.layer_scale.pack(side="left", fill="x", expand=True, padx=6)
            self.status = tk.Label(self.root, anchor="w", bd=1, relief="sunken")
            self.status.pack(side="bottom", fill="x")

        # --- служебное ---

        def editable(self):
            return True

        def push_undo(self):
            self.undo_stack.append(dict(self.voxels))
            if len(self.undo_stack) > 60:
                self.undo_stack.pop(0)

        def undo(self):
            if self.undo_stack:
                self.voxels = self.undo_stack.pop()
                self.redraw_all()

        def pick_color(self, idx):
            self.color_idx = max(0, min(255, idx))
            for i, sw in enumerate(self.swatches):
                sw.configure(highlightbackground="#ffd400" if i == idx else "#000")

        def on_layer(self, value):
            self.layer = int(float(value))
            self.layer_canvas.redraw()
            self.update_status()

        def set_layer(self, z):
            self.layer = max(0, min(self.size[2] - 1, z))
            self.layer_scale.set(self.layer)

        def apply_tool(self, x, y, force_eraser=False):
            sx, sy, sz = self.size
            if not (0 <= x < sx and 0 <= y < sy):
                return
            z = self.layer
            tool = "eraser" if force_eraser else self.tool.get()
            if tool == "brush":
                self.voxels[(x, y, z)] = self.color_idx
            elif tool == "eraser":
                self.voxels.pop((x, y, z), None)
            elif tool == "fill":
                self.flood_fill(x, y)
            self.layer_canvas.redraw()
            self.schedule_3d()
            self.update_status()

        def flood_fill(self, x, y):
            z = self.layer
            sx, sy, sz = self.size
            target = self.voxels.get((x, y, z))
            new = self.color_idx
            if target == new:
                return
            stack, seen = [(x, y)], set()
            while stack:
                cx, cy = stack.pop()
                if (cx, cy) in seen:
                    continue
                seen.add((cx, cy))
                if self.voxels.get((cx, cy, z)) != target:
                    continue
                self.voxels[(cx, cy, z)] = new
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < sx and 0 <= ny < sy:
                        stack.append((nx, ny))

        # --- файлы ---

        def new_model(self):
            ans = simpledialog.askstring(
                "Новая модель", "Размер по X (8–64):", parent=self.root) or "16"
            try:
                n = max(4, min(64, int(ans)))
            except ValueError:
                n = 16
            self.push_undo()
            self.size = (n, n, n)
            self.voxels = {}
            self.layer_scale.configure(to=n - 1)
            self.layer = n // 2
            self.layer_scale.set(self.layer)
            self.redraw_all()

        def open_dialog(self):
            path = filedialog.askopenfilename(
                title="Открыть модель",
                filetypes=[("Модели вокселей", "*.vox *.txt"),
                           ("MagicaVoxel", "*.vox"), ("Текст", "*.txt")])
            if path:
                try:
                    self.open_file(path)
                except Exception as e:
                    messagebox.showerror("Ошибка", str(e))

        def open_file(self, path):
            if path.lower().endswith(".vox"):
                size, palette, voxels = read_vox(path)
            else:
                size, palette, voxels = read_txt(path)
            self.size, self.palette, self.voxels = size, full_palette(palette), voxels
            self.undo_stack.clear()
            self.layer_scale.configure(to=size[2] - 1)
            self.layer = min(self.layer, size[2] - 1)
            self.layer_scale.set(self.layer)
            self.redraw_all()
            self.root.title("Воксельный редактор — " + os.path.basename(path))

        def save_file(self):
            if not getattr(self, "current_path", None):
                self.save_as()
            else:
                self.write_to(self.current_path)

        def save_as(self):
            path = filedialog.asksaveasfilename(
                defaultextension=".vox",
                filetypes=[("MagicaVoxel", "*.vox"), ("Текст", "*.txt")])
            if path:
                self.write_to(path)

        def write_to(self, path):
            try:
                if path.lower().endswith(".vox"):
                    save_vox(path, self.size, self.palette, self.voxels)
                else:
                    save_txt(path, self.size, self.palette, self.voxels)
                self.current_path = path
                self.root.title("Воксельный редактор — " + os.path.basename(path))
            except Exception as e:
                messagebox.showerror("Ошибка сохранения", str(e))

        def save_png(self):
            path = filedialog.asksaveasfilename(defaultextension=".png",
                                                filetypes=[("PNG", "*.png")])
            if path:
                self.fig.savefig(path, dpi=150, bbox_inches="tight")

        # --- перерисовка ---

        def redraw_all(self):
            self.layer_canvas.redraw()
            self.update_3d()
            self.update_status()

        def schedule_3d(self):
            if not self._dirty3d:
                self._dirty3d = True
                self.root.after_idle(self._do_3d)

        def _do_3d(self):
            self._dirty3d = False
            self.update_3d()

        def update_3d(self):
            draw_model(self.ax, self.voxels, self.size, self.palette)
            self.mpl.draw_idle()

        def update_status(self):
            z = self.layer + 1
            self.status.config(text="Вокселей: %d   |   Слой %d из %d   |   Инструмент: %s"
                               % (len(self.voxels), z, self.size[2], self.tool.get()))


def run_gui(filepath=None):
    if not TK_OK:
        print("Tkinter недоступен — запускайте: convert или render")
        sys.exit(1)
    import matplotlib
    matplotlib.use("TkAgg")
    root = tk.Tk()
    VoxelEditorApp(root, filepath)
    root.mainloop()


def run_convert(src, dst):
    if src.lower().endswith(".vox"):
        size, palette, voxels = read_vox(src)
    else:
        size, palette, voxels = read_txt(src)
    if dst.lower().endswith(".vox"):
        save_vox(dst, size, palette, voxels)
    else:
        save_txt(dst, size, palette, voxels)
    print("Готово:", dst)


def run_render(src, dst):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if src.lower().endswith(".vox"):
        size, palette, voxels = read_vox(src)
    else:
        size, palette, voxels = read_txt(src)
    fig = plt.figure(figsize=(6, 6), dpi=110)
    ax = fig.add_subplot(111, projection="3d")
    draw_model(ax, voxels, size, full_palette(palette))
    fig.savefig(dst, dpi=150, bbox_inches="tight")
    print("Готово:", dst)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "convert" and len(args) == 3:
        run_convert(args[1], args[2])
    elif args and args[0] == "render" and len(args) == 3:
        run_render(args[1], args[2])
    else:
        run_gui(args[0] if args else None)
