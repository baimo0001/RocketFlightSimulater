"""Render complete Matplotlib frames off the Tk event loop."""

from copy import deepcopy
from dataclasses import dataclass
import logging
from pathlib import Path
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from PIL import Image, ImageTk

from . import ui_style as ui
from .report import make_figure


log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlotView:
    width: int
    height: int
    dpi: float
    limits: tuple


class PlotRenderer:
    """Keep the Agg figure and its renderer on the drawing worker."""

    def __init__(self, result, kind):
        self.result = result
        self.kind = kind
        self.canvas = None

    def prepare(self):
        if self.canvas is None:
            figure = make_figure(self.result, self.kind)
            ui.style_plot(figure)
            self.canvas = FigureCanvasAgg(figure)
            self.result = None

    def _prepare(self, view):
        self.prepare()
        figure = self.canvas.figure
        figure.set_dpi(view.dpi)
        figure.set_size_inches(view.width / view.dpi, view.height / view.dpi, forward=False)
        if self.kind=='flight_combined' and not view.limits:
            # The dual-axis layout is fixed. Reserve physical space for both
            # labels once rather than solve constrained layout on every draw.
            w,h = figure.get_size_inches()
            if w>=4.5 and h>=2.4:
                figure.set_layout_engine('none')
                figure.subplots_adjust(left=.87/w,right=1.-.94/w,bottom=.62/h,top=1.-.22/h)
        for axis, limits in zip(figure.axes, view.limits):
            axis._set_view(limits)
        return figure

    def render(self, view):
        figure = self._prepare(view)
        # Copy the navigation state before draw() creates hundreds of cached
        # tick artists. The Tk figure never paints those artists itself.
        interaction_figure = deepcopy(figure) if not view.limits else None
        self.canvas.draw()
        pixels = self.canvas.buffer_rgba()
        image = Image.frombytes('RGBA', (pixels.shape[1], pixels.shape[0]), pixels.tobytes())
        positions = [(axis.get_position(original=True).bounds, axis.get_position().bounds)
                     for axis in figure.axes]
        # The toolbar needs a local figure for navigation. Once initialized, it
        # keeps its own axes and sends only the view limits back to Agg.
        return image, positions, interaction_figure

    def save(self, view, path, file_format):
        self._prepare(view).savefig(path, format=file_format)


class PlotCanvas(FigureCanvasTkAgg):
    """Keep the previous Tk image on screen until a new frame is ready."""

    def __init__(self, result, kind, master, executor, on_ready=None):
        self.executor = executor
        self.on_ready = on_ready
        self.preload_view = None
        self.plot_renderer = PlotRenderer(result, kind)
        self.prepare_future = executor.submit(self.plot_renderer.prepare)
        self.request = self.presented = None
        self.render_future = self.save_future = None
        self.resize_job = self.poll_job = None
        self.closed = False
        super().__init__(Figure(figsize=(4, 2)), master)
        widget = self.get_tk_widget()
        widget.configure(background=ui.VIEW)
        widget.itemconfigure(self._tkcanvas_image_region, anchor='nw')
        widget.coords(self._tkcanvas_image_region, 0, 0)
        self.loading = widget.create_text(0, 0, text='正在生成曲线…', fill=ui.MUTED)
        widget.bind('<Map>', self.resize, add='+')
        self.mpl_connect('close_event', self._close_plot)

    def preload(self, reference_view):
        """Prepare this tab's first frame using the visible sibling's size."""
        limits = tuple(axis._get_view() for axis in self.figure.axes)
        view = PlotView(reference_view.width, reference_view.height, reference_view.dpi, limits)
        self._set_device_pixel_ratio(view.dpi / self.figure._original_dpi)
        self.preload_view = self.request = view
        if self.render_future is None:
            self._start_render()

    def resize(self, event):
        widget = self.get_tk_widget()
        if self.loading is not None:
            widget.coords(self.loading, widget.winfo_width() / 2, widget.winfo_height() / 2)
        if self.resize_job is not None:
            widget.after_cancel(self.resize_job)
        self.resize_job = widget.after(3 if self.loading is not None else 55, self._draw_after_resize)

    def _draw_after_resize(self):
        self.resize_job = None
        self.draw()

    def _view(self):
        widget = self.get_tk_widget()
        return PlotView(widget.winfo_width(), widget.winfo_height(), self.figure.dpi,
                        tuple(axis._get_view() for axis in self.figure.axes))

    def draw(self):
        widget = self.get_tk_widget()
        if self.closed or not widget.winfo_ismapped():
            return
        view = self._view()
        if min(view.width, view.height) <= 1 or view == self.request:
            return
        self.request = view
        if self.render_future is None:
            self._start_render()

    def _start_render(self):
        self.rendering = self.request
        self.render_future = self.executor.submit(self.plot_renderer.render, self.rendering)
        self._queue_poll()

    def _queue_poll(self):
        if self.poll_job is None and (self.render_future is not None or self.save_future is not None):
            self.poll_job = self.get_tk_widget().after(5 if self.loading is not None else 16, self._poll)

    def _poll(self):
        self.poll_job = None
        if self.render_future is not None and self.render_future.done():
            completed = self.render_future
            self.render_future = None
            frame = None
            try:
                frame = completed.result()
            except Exception:
                log.exception('Could not draw plot')
                if self.loading is not None:
                    self.get_tk_widget().itemconfigure(self.loading, text='曲线生成失败')
            mapped = self.get_tk_widget().winfo_ismapped()
            if self.rendering != self.request and (mapped or self.preload_view == self.request):
                self._start_render()
            elif (frame is not None and self.rendering == self.request
                  and ((mapped and self.rendering == self._view())
                       or (not mapped and self.rendering == self.preload_view))):
                self._present(*frame)
            else:
                # Retry the same geometry when an unmounted view is shown again.
                self.request = None
        if self.save_future is not None and self.save_future.done():
            completed = self.save_future
            self.save_future = None
            self.toolbar.set_save_available(True)
            try:
                completed.result()
            except Exception as error:
                messagebox.showerror('图表保存失败', str(error), parent=self.get_tk_widget())
        if not self.closed:
            self._queue_poll()

    def _present(self, image, positions, interaction_figure):
        widget = self.get_tk_widget()
        view = self.rendering
        if interaction_figure is not None:
            # Preserve the callbacks already registered by the Tk toolbar.
            interaction_figure._canvas_callbacks = self.callbacks
            interaction_figure._original_dpi = self.figure._original_dpi
            interaction_figure.set_canvas(self)
            self.figure = interaction_figure
            self.figure.set_dpi(view.dpi)
        self.figure.set_size_inches(view.width / view.dpi, view.height / view.dpi, forward=False)
        for axis, (original, active) in zip(self.figure.axes, positions):
            axis._set_position(original, 'original')
            axis._set_position(active, 'active')
        photo = ImageTk.PhotoImage(image, master=widget)
        widget.itemconfigure(self._tkcanvas_image_region, image=photo)
        self._tkphoto = photo
        if self.loading is not None:
            widget.delete(self.loading)
            self.loading = None
            self.toolbar.enable_tools()
        self.presented = self.request = PlotView(view.width, view.height, view.dpi,
                                                  tuple(axis._get_view() for axis in self.figure.axes))
        self.preload_view = None
        if self.on_ready is not None:
            self.on_ready(self)

    def save_plot(self, path, file_format):
        if self.save_future is None and self.presented is not None and not self.closed:
            self.save_future = self.executor.submit(self.plot_renderer.save, self._view(), path, file_format)
            self.toolbar.set_save_available(False)
            self._queue_poll()

    def _close_plot(self, event):
        self.closed = True
        self.on_ready = None
        widget = self.get_tk_widget()
        for job in (self.resize_job, self.poll_job, self._idle_draw_id):
            if job is not None:
                widget.after_cancel(job)
        self.prepare_future.cancel()
        if self.render_future is not None:
            self.render_future.cancel()
        # Destroy Tk resources on their owning thread, before the remaining
        # Python figure cycles can be collected by an allocation-heavy worker.
        self._tkphoto = None
        self.figure.set_canvas(None)
        # NavigationToolbar owns the canvas too. Break the reverse link before
        # a worker's cyclic GC can reclaim a destroyed Tk object graph.
        self.toolbar = None


class ChineseToolbar(NavigationToolbar2Tk):
    toolitems = (('Home', '恢复原始视图', 'home', 'home'),
                 ('Back', '返回上一个视图', 'back', 'back'),
                 ('Forward', '前往下一个视图', 'forward', 'forward'),
                 (None, None, None, None), ('Pan', '拖动以平移视图', 'move', 'pan'),
                 ('Zoom', '框选缩放区域', 'zoom_to_rect', 'zoom'),
                 (None, None, None, None), ('Save', '保存当前图表', 'filesave', 'save_figure'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.configure(bg=ui.PANEL, bd=0)
        for child in self.winfo_children():
            child.configure(background=ui.PANEL)
            if isinstance(child, tk.Label):
                child.configure(foreground=ui.MUTED)
        for button in self._buttons.values():
            # Matplotlib's constructor calls its base image setter directly;
            # apply our dark-background version after its widgets exist.
            self._set_image_for_button(button)
            button.configure(state='disabled')
        self._label_font.configure(size=11)

    def destroy(self):
        if getattr(self,'_nebula_destroyed',False):return
        self._nebula_destroyed=True
        widgets=[self,*self.winfo_children()]
        super().destroy()
        # Tk images, fonts and variables must lose their final references on
        # this UI thread, even while pure Agg rendering continues in a worker.
        for widget in widgets:
            for name,value in tuple(vars(widget).items()):
                if isinstance(value,(tk.Variable,tk.Image,tkfont.Font,tk.Misc)):
                    setattr(widget,name,None)
        self._buttons.clear()
        self.canvas=None

    def set_message(self, message):
        message=str(message).replace('pan/zoom','平移视图').replace('zoom rect','框选缩放')
        super().set_message(message)

    def enable_tools(self):
        for button in self._buttons.values():
            button.configure(state='normal')
        self.set_history_buttons()

    def set_save_available(self, available):
        self._buttons['Save'].configure(state='normal' if available else 'disabled')

    def destroy(self):
        super().destroy()
        for button in self._buttons.values():
            button._ntimage = button._ntimage_alt = None
            if hasattr(button, 'var'):
                button.var = None
        self._buttons.clear()
        self.message = self._label_font = None
        self.canvas.toolbar = None
        self.canvas = None

    def _set_image_for_button(self, button):
        button.configure(bg=ui.PANEL, fg=ui.TEXT, activebackground=ui.SELECTED,
                         activeforeground=ui.TEXT, highlightthickness=0)
        if isinstance(button, tk.Checkbutton):
            button.configure(selectcolor=ui.SELECTED)
        super()._set_image_for_button(button)

    def save_figure(self, *args):
        formats = self.canvas.get_supported_filetypes_grouped()
        labels={'png':'PNG 图像','pdf':'PDF 文档','svg':'SVG 矢量图','jpeg':'JPEG 图像',
                'jpg':'JPEG 图像','tif':'TIFF 图像','tiff':'TIFF 图像','eps':'EPS 矢量图',
                'ps':'PostScript 文档','raw':'原始位图','rgba':'原始位图（透明通道）',
                'svgz':'压缩 SVG 矢量图','webp':'WebP 图像'}
        choices={labels.get(exts[0],name):exts for name,exts in sorted(formats.items())}
        selected = tk.StringVar(self, labels['png'])
        filename = filedialog.asksaveasfilename(
            parent=self, title='保存图表', initialfile='仿真曲线',
            filetypes=[(name,tuple(f'*.{ext}' for ext in exts)) for name,exts in choices.items()],
            typevariable=selected)
        if filename:
            path = Path(filename)
            file_format = path.suffix.removeprefix('.') or choices.get(selected.get(), ['png'])[0]
            if not path.suffix:
                path = path.with_suffix('.' + file_format)
            self.canvas.save_plot(path, file_format)
