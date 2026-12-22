"""Persist WebView2 window placement in Windows desktop coordinates."""
import json
import os
from pathlib import Path
import tempfile


def placement_path(name):
    directory = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return directory / "Shicang" / "data" / f"{name}-window.json"


def read_placement(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        bounds = [data[key] for key in ("x", "y", "width", "height")]
        if all(type(value) is int for value in bounds) and bounds[2] > 0 and bounds[3] > 0:
            return (*bounds, data.get("maximized") is True)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def fit_bounds(bounds, work_area, minimum):
    x, y, width, height = bounds
    left, top, available_width, available_height = work_area
    width = min(max(width, minimum[0]), available_width)
    height = min(max(height, minimum[1]), available_height)
    x = min(max(x, left), left + available_width - width)
    y = min(max(y, top), top + available_height - height)
    return x, y, width, height


def remember_window(window, name):
    path = placement_path(name)

    def restore():
        from System.Drawing import Rectangle
        from System.Windows.Forms import FormStartPosition, FormWindowState, Screen

        placement = read_placement(path)
        if placement is None:
            return
        x, y, width, height, maximized = placement
        form = window.native
        area = Screen.FromRectangle(Rectangle(x, y, width, height)).WorkingArea
        bounds = fit_bounds((x, y, width, height), (area.X, area.Y, area.Width, area.Height),
                            (form.MinimumSize.Width, form.MinimumSize.Height))
        form.StartPosition = FormStartPosition.Manual
        form.Bounds = Rectangle(*bounds)
        if maximized:
            form.WindowState = FormWindowState.Maximized

    def save():
        from System.Windows.Forms import FormWindowState

        form = window.native
        state = form.WindowState
        bounds = form.Bounds if state == FormWindowState.Normal else form.RestoreBounds
        if bounds.Width <= 0 or bounds.Height <= 0:
            return
        data = dict(x=int(bounds.X), y=int(bounds.Y), width=int(bounds.Width), height=int(bounds.Height),
                    maximized=state == FormWindowState.Maximized)
        temporary = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream)
            os.replace(temporary, path)
        except OSError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    window.events.before_show += restore
    window.events.closing += save
