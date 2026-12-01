import ctypes
import json
import logging
import time
from typing import Optional

import numpy as np
import SpoutGL

import gpu
from gpu_extras.presets import draw_texture_2d

from ..FrameBufferSharingServer import FrameBufferSharingServer
from ... import log

# OpenGL constants
GL_RGBA = 0x1908
GL_BGRA = 0x80E1
GL_FRAMEBUFFER_BINDING = 0x8CA6

# Size of the shared "frame info" memory buffer (JSON text, NDI-style metadata).
FRAME_INFO_SIZE = 512


def _gl_get_integer(pname):
    """glGetIntegerv through opengl32.dll (a GL 1.1 export, no PyOpenGL needed)."""
    value = ctypes.c_int(0)
    ctypes.windll.opengl32.glGetIntegerv(ctypes.c_uint(pname), ctypes.byref(value))
    return value.value


class SendStats:
    """Live numbers for the panel: measured send rate, which path is used, Spout's own frame count."""
    def __init__(self):
        self.frames = 0             # frames sent by us since start
        self.fps = 0.0              # measured over the last second
        self.path = "-"             # "GPU" or "CPU read-back"
        self.share_mode = "-"       # how Spout itself shares: "GL/DX interop" or "CPU"
        self.spout_frame = 0        # Spout's frame counter (what receivers see)
        self.late_frames = 0        # frames that arrived more than 1.5 intervals after the previous
        self.last_send_ms = 0.0
        self._window_start = None
        self._window_frames = 0
        self._last_time = None

    def tick(self, now, send_ms, expected_interval):
        self.frames += 1
        self.last_send_ms = send_ms
        if self._last_time is not None and expected_interval > 0:
            if now - self._last_time > expected_interval * 1.5:
                self.late_frames += 1
        self._last_time = now
        if self._window_start is None:
            self._window_start = now
            self._window_frames = 0
        self._window_frames += 1
        elapsed = now - self._window_start
        if elapsed >= 1.0:
            self.fps = self._window_frames / elapsed
            self._window_start = now
            self._window_frames = 0


class SpoutServer(FrameBufferSharingServer):
    def __init__(self, name: str = "SpoutServer"):
        super().__init__(name)
        self.ctx: Optional[SpoutGL.SpoutSender] = None
        self.width: int = 1920
        self.height: int = 1080
        self._frames_sent: int = 0

        # options, set by the operator before each frame
        self.gpu_send: bool = False        # try the zero-copy path (OpenGL backend only)
        self.send_frame_info: bool = False # write the frame info memory buffer
        self.expected_interval: float = 0.0
        self.frame_info_extra: dict = {}   # e.g. scene / layer, filled by the operator

        self.stats = SendStats()
        self._gpu_failed = False           # GPU path failed once: stay on the read-back path
        self._info_created = False
        self._info_failed = False

    def setup(self):
        # setup spout
        self.ctx = SpoutGL.SpoutSender()
        self.ctx.setSenderName(self.name)

    def draw_texture(self, offscreen: gpu.types.GPUOffScreen, rect_pos: tuple[int, int], width: int, height: int):
        draw_texture_2d(offscreen.texture_color, rect_pos, width, height)

    # --- sending -----------------------------------------------------------

    def _gpu_path_available(self):
        if not self.gpu_send or self._gpu_failed:
            return False
        try:
            return gpu.platform.backend_type_get() == 'OPENGL'
        except Exception:
            return False

    def _send_gpu(self, offscreen, is_flipped):
        """Zero-copy: Spout copies straight from the offscreen framebuffer on the GPU
        (the same idea as Syphon publishing a bound FBO). No read-back to the CPU."""
        texture = offscreen.texture_color
        width, height = texture.width, texture.height
        with offscreen.bind():
            fbo = _gl_get_integer(GL_FRAMEBUFFER_BINDING)
            if fbo == 0:
                raise RuntimeError("offscreen framebuffer id not found")
            ok = self.ctx.sendFbo(fbo, width, height, bool(is_flipped))
        self.width, self.height = width, height
        return ok

    def _send_readback(self, offscreen, is_flipped):
        # Get texture from offscreen
        texture = offscreen.texture_color

        # Update dimensions
        self.height = texture.height
        self.width = texture.width

        # Read texture data (GPU -> CPU; this waits for the GPU to finish the frame)
        texture_data = texture.read()

        # Blender 5.2 corrected GPU buffer strides (89a0750); transpose legacy layouts only.
        flat_np = np.asarray(texture_data, dtype=np.uint8)
        if flat_np.strides[-1] != flat_np.itemsize:
            flat_np = flat_np.transpose()

        # Reshape to image array (height, width, 4)
        image_array = flat_np.reshape(self.height, self.width, 4)

        # One-time diagnostic: tells whether Blender actually produced transparency
        # (as opposed to the receiving application ignoring the alpha channel).
        if self._frames_sent == 5:
            alpha = image_array[..., 3]
            log.info(f"[TextureSharing] '{self.name}' alpha channel: min={int(alpha.min())}, max={int(alpha.max())} "
                  "(min 255 = the image is fully opaque, Blender is not producing transparency)")

        # A flat, contiguous array for SpoutGL. Without a flip this is a view of the
        # read-back data (no copy); a flip needs one copy.
        if is_flipped:
            pixels = np.ascontiguousarray(np.flip(image_array, axis=0)).reshape(-1)
        else:
            pixels = np.ascontiguousarray(image_array).reshape(-1)

        # Send image via SpoutGL (CPU -> GPU again inside Spout)
        return self.ctx.sendImage(pixels, self.width, self.height, GL_RGBA, False, 0)

    def send_texture(self, offscreen: gpu.types.GPUOffScreen, width: int, height: int, is_flipped: bool = False):
        if not self.ctx:
            return

        t0 = time.perf_counter()
        self._frames_sent += 1

        success = False
        if self._gpu_path_available():
            try:
                success = self._send_gpu(offscreen, is_flipped)
                self.stats.path = "GPU"
            except Exception as e:
                success = False
                self._report_gpu_failure(e)
            if not success and not self._gpu_failed:
                self._report_gpu_failure("sendFbo returned False")

        if not success:
            success = self._send_readback(offscreen, is_flipped)
            self.stats.path = "CPU read-back"

        if not success:
            logging.warning("Could not send spout image.")
            return

        # Indicate that a frame is ready to read (Syphon-style "new frame" signal)
        self.ctx.setFrameSync(self.name)

        now = time.perf_counter()
        self.stats.tick(now, (now - t0) * 1000.0, self.expected_interval)
        self._update_spout_state()

        if self.send_frame_info:
            self._write_frame_info()

    def _report_gpu_failure(self, reason):
        self._gpu_failed = True
        print(f"[TextureSharing] '{self.name}': GPU send not possible ({reason}), "
              "using the CPU read-back path for this session.")

    def _update_spout_state(self):
        try:
            self.stats.spout_frame = int(self.ctx.getFrame())
            if self.ctx.getGLDX():
                self.stats.share_mode = "GL/DX interop"
            elif self.ctx.getCPU():
                self.stats.share_mode = "CPU"
        except Exception:
            pass

    # --- frame info (metadata next to the texture, borrowed from NDI) --------

    def _write_frame_info(self):
        if self._info_failed:
            return
        try:
            if not self._info_created:
                if not self.ctx.createMemoryBuffer(self.name, FRAME_INFO_SIZE):
                    raise RuntimeError("createMemoryBuffer returned False")
                self._info_created = True
            info = {
                "v": 1,
                "sender": self.name,
                "frame": self.stats.spout_frame,
                "seq": self.stats.frames,
                "time": round(time.time(), 4),
                "fps": round(self.stats.fps, 2),
                "w": self.width,
                "h": self.height,
                "path": self.stats.path,
            }
            info.update(self.frame_info_extra)
            text = json.dumps(info, separators=(",", ":"))
            length = len(text.encode("utf-8")) + 1   # include the terminating 0
            if length > FRAME_INFO_SIZE:
                text = text[:FRAME_INFO_SIZE - 2]
                length = len(text.encode("utf-8")) + 1
            if not self.ctx.writeMemoryBuffer(self.name, text, length):
                raise RuntimeError("writeMemoryBuffer returned False")
        except Exception as e:
            self._info_failed = True
            print(f"[TextureSharing] '{self.name}': frame info buffer disabled ({e})")

    # --- memory buffer API of the base class ---------------------------------

    def can_memory_buffer(self):
        return True

    def create_memory_buffer(self, texture_name: str, size: int):
        success = self.ctx.createMemoryBuffer(texture_name, size)

        if not success:
            logging.warning("Could not create memory buffer.")

        return

    def write_memory_buffer(self, texture_name: str, buffer):
        success = self.ctx.writeMemoryBuffer(texture_name, buffer, len(buffer))

        if not success:
            logging.warning("Could not write memory buffer.")

        return

    def release(self):
        if self.ctx:
            if self._info_created:
                try:
                    self.ctx.deleteMemoryBuffer()
                except Exception:
                    pass
            self.ctx.releaseSender()
