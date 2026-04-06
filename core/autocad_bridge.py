"""
AutoCAD COM Bridge — Connect to AutoCAD 2026 via pyautocad/win32com.
Provides functions to read entities, send commands, export DXF, and highlight issues.

Uses early binding (EnsureDispatch) to avoid late-binding GetIDsOfNames()
calls that AutoCAD rejects with RPC_E_CALL_REJECTED (-2147418111), which
win32com silently converts to <unknown>.Name AttributeError.

All COM operations run on a dedicated worker thread to maintain STA
apartment affinity for cross-process COM marshalling.
"""

import os
import time
import queue
import functools
import threading
import pythoncom
import win32com.client
import win32com.client.gencache
import win32gui
from typing import Optional

# Error code AutoCAD returns when it's busy
RPC_E_CALL_REJECTED = -2147418111


# ---------------------------------------------------------------------------
# Dedicated COM Thread — all AutoCAD COM calls are funneled through here
# ---------------------------------------------------------------------------

class _COMThread:
    """Single dedicated thread for all COM operations.
    COM STA objects are thread-affine: they can only be used from the thread
    that created them.  By routing every COM call through one persistent thread
    we eliminate cross-apartment proxy issues entirely.
    """

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="cadx-com-worker"
        )
        self._thread.start()

    def _run(self):
        pythoncom.CoInitialize()
        while True:
            pythoncom.PumpWaitingMessages()
            try:
                item = self._q.get(timeout=0.05)
            except queue.Empty:
                continue
            if item is None:
                break
            fn, event, result_box = item
            try:
                result_box["value"] = fn()
                result_box["ok"] = True
            except BaseException as e:
                result_box["error"] = e
                result_box["ok"] = False
            event.set()

    def run(self, fn, timeout: float = 120):
        """Submit *fn* (a zero-arg callable) and block until it completes."""
        if threading.current_thread() is self._thread:
            return fn()
        event = threading.Event()
        result_box: dict = {}
        self._q.put((fn, event, result_box))
        if not event.wait(timeout=timeout):
            raise TimeoutError(f"COM operation timed out after {timeout}s")
        if not result_box.get("ok"):
            raise result_box["error"]
        return result_box.get("value")


def _is_busy_error(exc):
    """Check if a COM error is RPC_E_CALL_REJECTED (AutoCAD busy)."""
    if isinstance(exc, pythoncom.com_error):
        return exc.hresult == RPC_E_CALL_REJECTED or (
            hasattr(exc, 'args') and len(exc.args) > 0 and exc.args[0] == RPC_E_CALL_REJECTED
        )
    return False


def _com_call(max_retries: int = 8, base_delay: float = 0.3):
    """Decorator: dispatch a bridge method to the COM thread with retry logic.

    Catches RPC_E_CALL_REJECTED (AutoCAD busy) and retries with exponential
    backoff.  On first busy error, sends ESC to cancel any pending command.
    On stale proxy errors, reconnects and retries.
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(self_bridge, *args, **kwargs):
            def _work():
                last_exc = None
                esc_sent = False
                for attempt in range(max_retries):
                    try:
                        return func(self_bridge, *args, **kwargs)
                    except pythoncom.com_error as e:
                        last_exc = e
                        if _is_busy_error(e):
                            if not esc_sent:
                                print(f"[CADX] AutoCAD busy in {func.__name__}, "
                                      f"sending ESC...")
                                self_bridge._cancel_pending_command()
                                esc_sent = True
                                time.sleep(1.0)
                            else:
                                delay = base_delay * (2 ** min(attempt, 4))
                                print(f"[CADX] AutoCAD still busy in "
                                      f"{func.__name__} "
                                      f"(attempt {attempt + 1}/{max_retries}), "
                                      f"retrying in {delay:.1f}s")
                                time.sleep(delay)
                                pythoncom.PumpWaitingMessages()
                        else:
                            delay = base_delay * (attempt + 1)
                            print(f"[CADX] COM error in {func.__name__} "
                                  f"(attempt {attempt + 1}/{max_retries}): {e}")
                            time.sleep(delay)
                            self_bridge._do_connect()
                    except AttributeError as e:
                        last_exc = e
                        delay = base_delay * (attempt + 1)
                        print(f"[CADX] Stale ref in {func.__name__} "
                              f"(attempt {attempt + 1}/{max_retries}): {e}")
                        time.sleep(delay)
                        self_bridge._do_connect()
                    except Exception:
                        raise
                raise last_exc
            return self_bridge._com.run(_work)
        return wrapper
    return decorator


class AutoCADBridge:
    """COM automation bridge to a running AutoCAD instance."""

    VALIDATION_LAYER = "CADX_VALIDATION"
    COLOR_CRITICAL = 1   # Red
    COLOR_WARNING = 2    # Yellow
    COLOR_INFO = 3       # Green
    COLOR_MARKER = 1     # Red

    def __init__(self):
        self.acad = None
        self.doc = None
        # Cached state — safe to read from any thread (plain Python objects)
        self._connected = False
        self._drawing_name = None
        # Single COM worker thread
        self._com = _COMThread()

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def _cancel_pending_command(self):
        """Send ESC keys to AutoCAD to cancel any pending command.

        When previous drawing commands leave AutoCAD's command line waiting
        for input, the Document COM interface rejects ALL calls with
        RPC_E_CALL_REJECTED.  Application-level properties (Name, HWND)
        still work, so we use app.HWND to focus the window and send ESC.
        """
        try:
            hwnd = self.acad.HWND
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.3)
            shell = win32com.client.Dispatch("WScript.Shell")
            for _ in range(5):
                shell.SendKeys("{ESC}")
                time.sleep(0.15)
            time.sleep(1.0)
        except Exception as e:
            print(f"[CADX] _cancel_pending_command: {e}")

    def _do_connect(self):
        """Actual COM connect logic.  MUST run on the COM thread.

        Uses EnsureDispatch (early binding) instead of Dispatch (late binding).
        Late binding calls GetIDsOfNames() for every property access, which AutoCAD
        rejects with RPC_E_CALL_REJECTED when busy — win32com silently converts
        this to AttributeError('<unknown>.Name'), making it look like a zombie proxy.
        Early binding uses cached DISPIDs from the type library, bypassing
        GetIDsOfNames() entirely.

        If the Document interface rejects calls, sends ESC keys to cancel any
        pending command and retries.
        """
        last_err = None
        esc_sent = False

        for attempt in range(10):
            try:
                self.doc = None
                self.acad = None
                pythoncom.CoInitialize()

                # Early binding — generates Python wrappers from AutoCAD's type library
                self.acad = win32com.client.gencache.EnsureDispatch("AutoCAD.Application")
                self.acad.Visible = True

                # Application-level always works; Document may be blocked
                self.doc = self.acad.ActiveDocument

                # This is the call that fails when AutoCAD has a pending command
                name = self.doc.Name
                self._drawing_name = name
                self._connected = True
                print(f"[CADX] Connected to AutoCAD — document: {name}")
                return
            except pythoncom.com_error as e:
                last_err = e
                if _is_busy_error(e) and not esc_sent:
                    # Document is busy — cancel any pending command via ESC keys
                    print(f"[CADX] AutoCAD Document busy (attempt {attempt + 1}/10), "
                          f"sending ESC to cancel pending command...")
                    if self.acad:
                        self._cancel_pending_command()
                    esc_sent = True
                    time.sleep(1.0)
                elif _is_busy_error(e):
                    delay = 0.5 * (2 ** min(attempt, 4))
                    print(f"[CADX] AutoCAD still busy (attempt {attempt + 1}/10), "
                          f"retrying in {delay:.1f}s")
                    time.sleep(delay)
                    pythoncom.PumpWaitingMessages()
                else:
                    print(f"[CADX] _do_connect attempt {attempt + 1}/10 "
                          f"COM error: {e}")
                    time.sleep(1.0 * (attempt + 1))
                # Keep acad reference alive for ESC key sending
                if not _is_busy_error(e):
                    self.doc = None
                    self.acad = None
            except Exception as e:
                last_err = e
                self.doc = None
                self.acad = None
                print(f"[CADX] _do_connect attempt {attempt + 1}/10 failed: {e}")
                time.sleep(1.0 * (attempt + 1))

        self._connected = False
        self._drawing_name = None
        raise RuntimeError(f"Cannot connect to AutoCAD after 10 attempts: {last_err}")

    def connect(self) -> bool:
        """Connect to a running AutoCAD instance (dispatched to COM thread)."""
        try:
            self._com.run(self._do_connect)
            return True
        except Exception as e:
            self._connected = False
            self._drawing_name = None
            print(f"[CADX] Failed to connect to AutoCAD: {e}")
            return False

    @property
    def model_space(self):
        return self.doc.ModelSpace

    @property
    def drawing_name(self) -> str:
        return self._drawing_name or ""

    # ------------------------------------------------------------------
    # DXF Export
    # ------------------------------------------------------------------

    @_com_call()
    def export_dxf(self, output_path: str) -> str:
        """Save current drawing as DXF for analysis."""
        if not self.doc:
            raise RuntimeError("No active AutoCAD document")
        abs_path = os.path.abspath(output_path)
        # SaveAs type 1 = acR2018_dxf for modern DXF
        self.doc.SaveAs(abs_path, 1)  # DXF R2018
        return abs_path

    @_com_call()
    def export_dxf_copy(self, output_dir: str) -> str:
        """Export a DXF copy without overwriting the current drawing."""
        if not self.doc:
            raise RuntimeError("No active AutoCAD document")
        base = os.path.splitext(self.doc.Name)[0]
        dxf_path = os.path.join(os.path.abspath(output_dir), f"{base}_cadx.dxf")
        # Use wblock to write the entire drawing to a new file
        self.doc.SendCommand(f'-DXFOUT\n{dxf_path}\nV\nR2018\n16\n\n')
        time.sleep(2)  # wait for export to finish
        return dxf_path

    # ------------------------------------------------------------------
    # Send Commands
    # ------------------------------------------------------------------

    @_com_call()
    def send_command(self, command: str):
        """Send a raw command string to AutoCAD command line.
        Commands must end with \\n for enter.
        """
        if not self.doc:
            raise RuntimeError("No active AutoCAD document")
        self.doc.SendCommand(command + "\n")

    def send_commands(self, commands: list[str]):
        """Send a sequence of commands."""
        for cmd in commands:
            self.send_command(cmd)
            time.sleep(0.3)

    # ------------------------------------------------------------------
    # Entity Reading
    # ------------------------------------------------------------------

    @_com_call(max_retries=3)
    def get_all_entities(self) -> list[dict]:
        """Read all entities from model space as dicts with full geometry data."""
        entities = []
        ms = self.model_space
        for i in range(ms.Count):
            ent = ms.Item(i)
            info = {
                "index": i,
                "type": ent.EntityName,
                "layer": ent.Layer,
                "handle": ent.Handle,
                "color": ent.color,
            }
            try:
                info["start"] = (ent.StartPoint[0], ent.StartPoint[1])
                info["end"] = (ent.EndPoint[0], ent.EndPoint[1])
            except Exception:
                pass
            try:
                info["center"] = (ent.Center[0], ent.Center[1])
                info["radius"] = ent.Radius
            except Exception:
                pass
            try:
                coords = list(ent.Coordinates)
                # Coordinates come as flat (x1,y1,x2,y2,...) for lwpolylines
                points = []
                for j in range(0, len(coords), 2):
                    points.append((coords[j], coords[j + 1]))
                info["points"] = points
            except Exception:
                pass
            # Closed flag for polylines
            try:
                info["closed"] = bool(ent.Closed)
            except Exception:
                pass
            # Area for closed polylines / circles
            try:
                info["area"] = ent.Area
            except Exception:
                pass
            # Length for lines, polylines, arcs
            try:
                info["length"] = ent.Length
            except Exception:
                pass
            # Text content for TEXT, MTEXT, DIMENSION
            try:
                info["text"] = ent.TextString
            except Exception:
                pass
            # Dimension measurement
            try:
                info["measurement"] = ent.Measurement
            except Exception:
                pass
            entities.append(info)
        return entities

    def get_entities_on_layer(self, layer_name: str) -> list[dict]:
        """Get all entities on a specific layer."""
        return [e for e in self.get_all_entities() if e["layer"] == layer_name]

    @_com_call()
    def get_all_layers(self) -> list[str]:
        """Return all layer names from the drawing."""
        layers = []
        for i in range(self.doc.Layers.Count):
            layers.append(self.doc.Layers.Item(i).Name)
        return layers

    # ------------------------------------------------------------------
    # Layer Management
    # ------------------------------------------------------------------

    @_com_call()
    def ensure_layer(self, name: str, color: int = 7):
        """Create a layer if it doesn't exist."""
        try:
            self.doc.Layers.Add(name)
        except pythoncom.com_error:
            pass  # layer already exists — that's fine
        layer = self.doc.Layers.Item(name)
        layer.color = color

    def clear_validation_layer(self):
        """Remove all entities on the CADX_VALIDATION layer."""
        self.send_command(f'-LAYDEL\nN\n{self.VALIDATION_LAYER}\n\nY\n')
        time.sleep(0.5)
        self.ensure_layer(self.VALIDATION_LAYER, self.COLOR_MARKER)

    # Design layers used by the generator
    DESIGN_LAYERS = ["WALLS", "DOORS", "WINDOWS", "ROOMS", "TEXT",
                     "DIMENSIONS", "ZONES", "BOUNDARY", "OPENINGS", "PARTITIONS"]

    def clear_design_layers(self):
        """Remove all entities on design layers so a new/modified drawing replaces the old one."""
        for layer_name in self.DESIGN_LAYERS:
            try:
                self.send_command(f'-LAYDEL\nN\n{layer_name}\n\nY\n')
                time.sleep(0.6)  # give AutoCAD time to process each layer deletion
            except Exception:
                pass  # layer may not exist yet — that's fine

    # ------------------------------------------------------------------
    # Highlighting / Markers
    # ------------------------------------------------------------------

    def _point(self, x: float, y: float, z: float = 0.0):
        """Create a COM-compatible 3D point."""
        return win32com.client.VARIANT(
            pythoncom.VT_ARRAY | pythoncom.VT_R8, (x, y, z)
        )

    @_com_call()
    def add_circle_marker(self, x: float, y: float, radius: float = 500.0, color: int = 1):
        """Draw a circle marker at (x, y) on the validation layer."""
        self.ensure_layer(self.VALIDATION_LAYER, color)
        center = self._point(x, y)
        circle = self.model_space.AddCircle(center, radius)
        circle.Layer = self.VALIDATION_LAYER
        circle.color = color
        return circle

    @_com_call()
    def add_text_marker(self, x: float, y: float, text: str,
                        height: float = 200.0, color: int = 1):
        """Add a text annotation at (x, y) on the validation layer."""
        self.ensure_layer(self.VALIDATION_LAYER, color)
        insert_pt = self._point(x, y + 600)  # offset above marker
        mtext = self.model_space.AddMText(insert_pt, 5000.0, text)
        mtext.Layer = self.VALIDATION_LAYER
        mtext.color = color
        mtext.Height = height
        return mtext

    def highlight_issue(self, x: float, y: float, message: str,
                        severity: str = "CRITICAL"):
        """Place a circle marker + text at an issue location."""
        color_map = {
            "CRITICAL": self.COLOR_CRITICAL,
            "WARNING": self.COLOR_WARNING,
            "INFO": self.COLOR_INFO,
        }
        color = color_map.get(severity, self.COLOR_CRITICAL)
        self.add_circle_marker(x, y, radius=500.0, color=color)
        label = f"[{severity}] {message}"
        self.add_text_marker(x, y, label, color=color)

    @_com_call()
    def highlight_entity_by_handle(self, handle: str, color: int = 1):
        """Change the color of an entity by its handle."""
        self.send_command(f'(entmod (subst (cons 62 {color}) (assoc 62 (entget (handent "{handle}"))) (entget (handent "{handle}"))))')

    # ------------------------------------------------------------------
    # Drawing Primitives (used by design generator)
    # ------------------------------------------------------------------

    @_com_call()
    def draw_line(self, x1: float, y1: float, x2: float, y2: float,
                  layer: str = "0"):
        """Draw a line from (x1,y1) to (x2,y2)."""
        p1 = self._point(x1, y1)
        p2 = self._point(x2, y2)
        line = self.model_space.AddLine(p1, p2)
        line.Layer = layer
        return line

    @_com_call()
    def draw_rectangle(self, x: float, y: float, width: float, height: float,
                       layer: str = "0"):
        """Draw a closed rectangle as a lightweight polyline."""
        points = win32com.client.VARIANT(
            pythoncom.VT_ARRAY | pythoncom.VT_R8,
            [x, y, x + width, y, x + width, y + height, x, y + height],
        )
        pline = self.model_space.AddLightWeightPolyline(points)
        pline.Closed = True
        pline.Layer = layer
        return pline

    @_com_call()
    def draw_arc(self, cx: float, cy: float, radius: float,
                 start_angle: float, end_angle: float, layer: str = "0"):
        """Draw an arc (angles in radians)."""
        center = self._point(cx, cy)
        arc = self.model_space.AddArc(center, radius, start_angle, end_angle)
        arc.Layer = layer
        return arc

    @_com_call()
    def add_text(self, x: float, y: float, text: str, height: float = 150.0,
                 layer: str = "0"):
        """Add single-line text."""
        pt = self._point(x, y)
        txt = self.model_space.AddText(text, pt, height)
        txt.Layer = layer
        return txt

    def zoom_extents(self):
        """Zoom to fit all entities."""
        self.send_command("ZOOM\nE\n")

    def regen(self):
        """Regenerate the drawing."""
        self.send_command("REGEN\n")
