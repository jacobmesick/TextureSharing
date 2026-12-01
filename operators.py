from typing import Any

import bpy
import gpu
import re
import time
import functools
from bpy.app.handlers import persistent
from gpu_extras.presets import draw_texture_2d

import json

from dataclasses import dataclass

try:
    from .fbs.FrameBufferSharingServer import FrameBufferSharingServer
    from .fbs.FrameBufferSharingClient import FrameBufferSharingClient
    from .fbs.FrameBufferDirectory import FrameBufferDirectory
except ModuleNotFoundError as ex:
    print(f"Could not load FrameSharingModule: {ex}")

import uuid

from . import log

fb_directories = dict()

needsRedraw = False

def add_streaming_type_ndi(dirs):
    dir = FrameBufferDirectory.create("NDI_FrameBufferDirectory", "NDI")
    dir.setup()
    dirs["NDI"] = dir

def add_streaming_type_omt(dirs):
    dir = FrameBufferDirectory.create("OMT_FrameBufferDirectory", "OMT")
    dir.setup()
    dirs["OMT"] = dir

def add_streaming_type_spout(dirs):
    dir = FrameBufferDirectory.create("Spout_FrameBufferDirectory", "SPOUT")
    dir.setup()
    dirs["SPOUT"] = dir

# Runtime bookkeeping. Everything is keyed by the unique id (dbID) that is also
# stored in the camera / receiver settings.
db_frameHandle = {}         # (unused) frame metadata handlers
db_drawHandle = {}          # sender: the draw handler
db_cameraInstances = {}     # sender: the server instance
db_captureStates = {}       # sender: offscreen buffer + bookkeeping
db_redrawTimers = {}        # sender: timers that keep the viewport redrawing (steady stream)
db_senderCameras = {}       # sender: name of the camera data it belongs to
db_timerCaptures = {}       # sender in 'render without viewport' mode: what the capture timer needs
db_writeTimerHandle = {}    # receiver: the timer that pulls new frames
db_clientInstances = {}     # receiver: the client instance

# Film transparency is borrowed from the scene while a transparent sender is
# running and handed back afterwards.
db_filmTransparentRefs = {}    # scene name -> [original film_transparent, number of users]
db_filmTransparentOwners = {}  # dbID -> scene name

# Only one 3D viewport region drives a capture per redraw cycle. If that region
# stops drawing for this long, another region may take over.
OWNER_TIMEOUT = 0.25

# Shortest wait between two frames of the render-without-viewport timer, so that
# Blender's event loop always gets a turn (keeps the UI responsive).
MIN_TIMER_WAIT = 0.001


@dataclass
class FrameMetDataBuffer:
    content: str = ""

class CaptureState:
    """Holds the offscreen buffer of one sending camera plus which viewport region drives it."""
    def __init__(self, offscreen):
        self.offscreen = offscreen
        self.owner = None
        self.last_time = 0.0
        self.warned = False
        self.scene_key = None   # (scene name, layer name) that was rendered last
        self.t_start = None     # timing statistics (see record_timing)
        self.t_frames = 0
        self.t_draw = 0.0
        self.t_send = 0.0

    def record_timing(self, name, draw_s, send_s):
        now = time.monotonic()
        if self.t_start is None:
            self.t_start = now
        self.t_frames += 1
        self.t_draw += draw_s
        self.t_send += send_s
        elapsed = now - self.t_start
        if elapsed >= 5.0:
            n = self.t_frames
            print(f"[TextureSharing] '{name}': {n / elapsed:.1f} fps sent | "
                  f"draw call {self.t_draw / n * 1000:.1f} ms | read-back + send {self.t_send / n * 1000:.1f} ms (per frame)")
            self.t_start = None
            self.t_frames = 0
            self.t_draw = 0.0
            self.t_send = 0.0

def frame_metadata(name, frame_metadata_buffer):
    def handler(scene, depsgraph):
        camera = scene.objects.get(name)
        if not camera:
            return
        container = {}
        container['version'] = 1
        container['frame'] = scene.frame_current
        container['ts'] = 0
        extrinsic = {}
        extrinsic['pos'] = [camera.location[0], camera.location[1], camera.location[2]]
        extrinsic['quat'] = [camera.rotation_quaternion[0], camera.rotation_quaternion[1], camera.rotation_quaternion[2], camera.rotation_quaternion[3]]
        extrinsic['matrix'] = [camera.matrix_world[0][0], camera.matrix_world[0][1], camera.matrix_world[0][2], camera.matrix_world[0][3], camera.matrix_world[1][0], camera.matrix_world[1][1], camera.matrix_world[1][2], camera.matrix_world[1][3], camera.matrix_world[2][0], camera.matrix_world[2][1], camera.matrix_world[2][2], camera.matrix_world[2][3], camera.matrix_world[3][0], camera.matrix_world[3][1], camera.matrix_world[3][2], camera.matrix_world[3][3]]
        container['extrinsic'] = extrinsic
        fraMeDaPro = {}
        fraMeDaPro['freMeDaPro'] = container
        frame_metadata_buffer.content = json.dumps(fraMeDaPro)
    return handler


#######################################
#  Helpers                            #
#######################################

def _find_view3d(workspace_name, context):
    """Find a 3D viewport (space, region) to take the shading settings from.

    Looks in the configured workspace first, then in the current window.
    Returns (None, None) if there is none.
    """
    screens = []
    workspace = bpy.data.workspaces.get(workspace_name)
    if workspace is not None:
        screens.extend(workspace.screens)
    if context.window is not None:
        screens.append(context.window.screen)

    for screen in screens:
        for area in screen.areas:
            if area.type != 'VIEW_3D':
                continue
            space = area.spaces.active
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if space is not None and space.type == 'VIEW_3D' and region is not None:
                return space, region
    return None, None

def _camera_object(context, camera):
    """The object that uses the given camera data (the active one if it matches)."""
    ob = context.object
    if ob is not None and ob.data == camera:
        return ob
    for o in bpy.data.objects:
        if o.type == 'CAMERA' and o.data == camera:
            return o
    return None

def _prime_scene(window, scene, layer):
    """Quickly open the scene and layer in the window and switch back.

    Blender can crash when drawing a scene that has never been shown in a window.
    """
    if window is None:
        wm = bpy.context.window_manager
        window = wm.windows[0] if wm is not None and len(wm.windows) > 0 else None
    if window is None:
        return
    currentScene = window.scene
    currentLayer = window.view_layer
    window.scene = scene
    window.view_layer = layer
    window.scene = currentScene
    window.view_layer = currentLayer

def _frame_interval(scene):
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    return min(max(1.0 / max(fps, 1.0), 1.0 / 120.0), 1.0)

def _film_transparent_acquire(dbID, scene):
    ref = db_filmTransparentRefs.get(scene.name)
    if ref is None:
        db_filmTransparentRefs[scene.name] = [scene.render.film_transparent, 1]
    else:
        ref[1] += 1
    db_filmTransparentOwners[dbID] = scene.name
    scene.render.film_transparent = True

def _film_transparent_release(dbID):
    scene_name = db_filmTransparentOwners.pop(dbID, None)
    if scene_name is None:
        return
    ref = db_filmTransparentRefs.get(scene_name)
    if ref is None:
        return
    ref[1] -= 1
    if ref[1] <= 0:
        db_filmTransparentRefs.pop(scene_name, None)
        scene = bpy.data.scenes.get(scene_name)
        if scene is not None:
            scene.render.film_transparent = ref[0]

def _stream_interval(settings):
    """Seconds between frames: the Stream FPS setting, else the scene frame rate, else 30 fps."""
    if settings is not None:
        if settings.stream_fps > 0:
            return 1.0 / settings.stream_fps
        scene = bpy.data.scenes.get(settings.scene)
        if scene is not None:
            return _frame_interval(scene)
    return 1.0 / 30.0

def _redraw_timer(dbID):
    # Keeps a 3D viewport redrawing so the draw handler (which does the sending)
    # keeps running while the viewport is otherwise idle. The rate is read every
    # time, so "Stream FPS" can be changed while sending.
    if dbID not in db_drawHandle:
        return None

    camera = bpy.data.cameras.get(db_senderCameras.get(dbID, ""))
    interval = _stream_interval(camera.TEXS_share if camera is not None else None)

    wm = bpy.context.window_manager
    if wm is not None:
        for window in wm.windows:
            for area in window.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
                    return interval
    return interval

def _visible_view3d_region():
    """A drawn 3D viewport region from any open window (the same kind of region the draw handler gets)."""
    wm = bpy.context.window_manager
    if wm is None:
        return None
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                region = next((r for r in area.regions if r.type == 'WINDOW'), None)
                if region is not None:
                    return region
    return None

def _capture_timer(dbID):
    # "Render without viewport": the frame is rendered from a timer, so the 3D viewport
    # does not have to redraw (and render the scene a second time) for every frame.
    entry = db_timerCaptures.get(dbID)
    if dbID not in db_drawHandle or entry is None:
        return None
    camera_name, object_name, state, sender = entry

    started = time.perf_counter()
    camera = bpy.data.cameras.get(camera_name)
    settings = camera.TEXS_share if camera is not None else None
    interval = _stream_interval(settings)
    if settings is None:
        return interval

    try:
        # shading comes from the chosen workspace, the region from a drawn viewport (as in the draw handler)
        space, workspace_region = _find_view3d(settings.workspace, bpy.context)
        region = _visible_view3d_region() or workspace_region
        if space is None or region is None:
            if not state.warned:
                state.warned = True
                print("TextureSharing: no 3D viewport area found to render with, not sending.")
            return interval
        _capture_frame(region, camera_name, object_name, space, state, sender, False)
    except Exception as e:
        print(f"TextureSharing: rendering without a viewport failed ({e}). Sending was stopped; "
              "untick 'Render without viewport' to use the normal mode.")
        _teardown_sender(dbID)
        settings["enable"] = 0
        settings["dbID"] = "off"
        return None

    # The time this frame took counts towards the interval. Waiting the whole interval
    # after the work would give a lower rate than set (15 ms of work at 60 fps = 32 fps).
    return max(interval - (time.perf_counter() - started), MIN_TIMER_WAIT)

def _tag_properties_redraw(state):
    now = time.monotonic()
    if now - getattr(state, "ui_redraw_time", 0.0) < 1.0:
        return
    state.ui_redraw_time = now
    wm = bpy.context.window_manager
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == 'PROPERTIES':
                area.tag_redraw()

def sender_stats(settings):
    """Live numbers of a running Spout sender for the panel, or None."""
    sender = db_cameraInstances.get(settings.dbID)
    return getattr(sender, "stats", None)

def _teardown_sender(dbID):
    """Stop and free everything that belongs to one sending camera. Safe to call twice."""
    handle = db_drawHandle.pop(dbID, None)
    if handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        except Exception as e:
            print(f"TextureSharing: could not remove draw handler: {e}")

    timer = db_redrawTimers.pop(dbID, None)
    if timer is not None:
        try:
            bpy.app.timers.unregister(timer)
        except ValueError:
            pass

    sender = db_cameraInstances.pop(dbID, None)
    if sender is not None:
        try:
            sender.release()
        except Exception as e:
            print(f"TextureSharing: could not release sender: {e}")

    state = db_captureStates.pop(dbID, None)
    if state is not None:
        try:
            state.offscreen.free()
        except Exception as e:
            print(f"TextureSharing: could not free offscreen: {e}")

    _film_transparent_release(dbID)
    db_senderCameras.pop(dbID, None)
    db_timerCaptures.pop(dbID, None)

def _teardown_receiver(dbID):
    """Stop and free everything that belongs to one texture receiver. Safe to call twice."""
    timer = db_writeTimerHandle.pop(dbID, None)
    if timer is not None:
        try:
            bpy.app.timers.unregister(timer)
        except ValueError:
            pass

    client = db_clientInstances.pop(dbID, None)
    if client is not None:
        try:
            client.release()
        except Exception as e:
            print(f"TextureSharing: could not release receiver: {e}")

def cleanup_all():
    for dbID in list(set(db_drawHandle) | set(db_cameraInstances) | set(db_captureStates)):
        _teardown_sender(dbID)
    for dbID in list(set(db_writeTimerHandle) | set(db_clientInstances)):
        _teardown_receiver(dbID)

@persistent
def _on_load_pre(_dummy):
    # The handlers hold references to data of the file that is about to be replaced.
    cleanup_all()

@persistent
def _on_load_post(_dummy):
    # Runtime state is not saved, so a sender / receiver that was enabled when the
    # file was saved is not actually running. Reset the flags without firing the
    # update callbacks (item assignment writes the stored value directly).
    for camera in bpy.data.cameras:
        settings = getattr(camera, "TEXS_share", None)
        if settings is not None:
            try:
                settings["enable"] = 0
                settings["dbID"] = "off"
            except Exception:
                pass
    for scene in bpy.data.scenes:
        for item in getattr(scene, "TEXS_imgs", []):
            try:
                item["enable"] = 0
                item["dbID"] = "off"
            except Exception:
                pass


#######################################
#  Sending                            #
#######################################

# function for the draw handler to capture the texture from the perspective of the camera.
# Datablocks (camera, object, scene, layer) are looked up by name on every call:
# undo and some edits replace them in memory, so references kept from the time
# sending was enabled can go stale.
def texshare_capture(camera_name, object_name, space, state, spyphonSender):
    context = bpy.context
    region_now = context.region
    if region_now is None:
        return

    # This handler is called for every 3D viewport region. With several viewports
    # open, only one of them may drive the capture, otherwise a frame is rendered
    # and sent once per viewport.
    region_id = region_now.as_pointer()
    now = time.monotonic()
    if state.owner is not None and state.owner != region_id and (now - state.last_time) < OWNER_TIMEOUT:
        return
    state.owner = region_id
    state.last_time = now

    _capture_frame(region_now, camera_name, object_name, space, state, spyphonSender, True)

# Renders one frame of the camera and sends it. Used by the draw handler
# (in_viewport=True) and by the timer of "Render without viewport".
def _capture_frame(region, camera_name, object_name, space, state, spyphonSender, in_viewport):
    context = bpy.context
    camera = bpy.data.cameras.get(camera_name)
    obj = bpy.data.objects.get(object_name)
    guivars = camera.TEXS_share if camera is not None else None

    # the scene and layer to render are read on every frame, so they can be
    # changed while sending
    scene = bpy.data.scenes.get(guivars.scene) if guivars is not None else None
    layer = None
    if scene is not None:
        layer = scene.view_layers.get(guivars.layer)
        if layer is None and len(scene.view_layers) > 0:
            layer = scene.view_layers[0]

    if camera is None or obj is None or layer is None:
        # renamed or deleted while sending
        if not state.warned:
            state.warned = True
            print(f"TextureSharing: camera '{camera_name}' / object '{object_name}' / scene / layer not found, "
                  "not sending. (Renaming the camera or its object while sending is not supported.)")
        return
    state.warned = False

    dWIDTH = guivars.capture_width
    dHEIGHT = guivars.capture_height
    applyCM = guivars.applyColorManagmentSettings

    # the scene or layer was changed while sending: start from a fresh buffer so nothing
    # cached from the previous scene can be reused
    if state.scene_key != (scene.name, layer.name):
        if state.scene_key is not None:
            log.info(f"TextureSharing: '{camera_name}' now renders scene '{scene.name}', layer '{layer.name}'")
            state.offscreen.free()
            state.offscreen = gpu.types.GPUOffScreen(dWIDTH, dHEIGHT)
        state.scene_key = (scene.name, layer.name)

    # a scene that is not the window's active scene is not re-evaluated by Blender itself
    if scene != getattr(context, "scene", None):
        depsgraph = getattr(layer, "depsgraph", None)
        if depsgraph is not None:
            depsgraph.update()

    # the resolution can be changed while sending: rebuild the offscreen buffer to match
    offscreen = state.offscreen
    if offscreen.width != dWIDTH or offscreen.height != dHEIGHT:
        offscreen.free()
        offscreen = state.offscreen = gpu.types.GPUOffScreen(dWIDTH, dHEIGHT)

    view_matrix = obj.matrix_world.inverted()
    projection_matrix = obj.calc_matrix_camera(
        context.evaluated_depsgraph_get(), x=dWIDTH, y=dHEIGHT)

    timing = guivars.print_timing
    if timing:
        t0 = time.perf_counter()

    offscreen.draw_view3d(
        scene,
        layer,
        space,
        region,
        view_matrix,
        projection_matrix,
        do_color_management=applyCM,
        draw_background=not guivars.backgroundTransparent)

    if timing:
        t1 = time.perf_counter()

    # the preview draws into the viewport, which only works inside its draw callback
    if in_viewport and guivars.preview:
        gpu.state.depth_test_set("NONE")
        spyphonSender.draw_texture(offscreen, (10, 10), dWIDTH / 4, dHEIGHT / 4)

    if timing:
        t2 = time.perf_counter()

    # options of the Spout sender (GPU send, frame info); other senders ignore them
    if hasattr(spyphonSender, "gpu_send"):
        spyphonSender.gpu_send = guivars.gpu_send
        spyphonSender.send_frame_info = guivars.send_frame_info
        spyphonSender.expected_interval = _stream_interval(guivars)
        spyphonSender.frame_info_extra = {"scene": scene.name, "layer": layer.name}

    spyphonSender.send_texture(offscreen, dWIDTH, dHEIGHT, guivars.isflipped)

    # keep the live numbers in the camera panel up to date (about once a second)
    if hasattr(spyphonSender, "stats"):
        _tag_properties_redraw(state)

    if timing:
        # the read-back waits for the GPU to finish the frame, so it includes the real render time
        state.record_timing(camera_name, t1 - t0, time.perf_counter() - t2)

# main function called when the settings 'enable' property is changed
def texshare_send(self, context):
    guivars = self
    camera = self.id_data

    # my database ID
    dbID = guivars.dbID

    # if streaming has been enabled and no id has yet been stored in the db
    if guivars.enable == 1 and dbID not in db_drawHandle:

        space, region = _find_view3d(guivars.workspace, context)
        if space is None:
            print(f"TextureSharing: no 3D viewport found in workspace '{guivars.workspace}'. "
                  "Pick a workspace that contains a 3D viewport.")
            guivars["enable"] = 0
            return

        myScene = bpy.data.scenes.get(guivars.scene)
        myLayer = myScene.view_layers.get(guivars.layer) if myScene else None
        if myLayer is None:
            print(f"TextureSharing: scene '{guivars.scene}' / layer '{guivars.layer}' not found.")
            guivars["enable"] = 0
            return

        cameraObject = _camera_object(context, camera)
        if cameraObject is None:
            print(f"TextureSharing: no camera object uses the camera data '{camera.name}'.")
            guivars["enable"] = 0
            return

        # first we create a unique identifier for the reference db dicts
        dbID = str(uuid.uuid1())

        try:
            # create a new sender instance
            fbSender = FrameBufferSharingServer.create(camera.name, guivars.streaming_type, guivars.steady_stream)
            fbSender.setup()
            db_cameraInstances[dbID] = fbSender
            db_senderCameras[dbID] = camera.name

            # create a off screen renderer
            offscreen = gpu.types.GPUOffScreen(guivars.capture_width, guivars.capture_height)
            state = CaptureState(offscreen)
            db_captureStates[dbID] = state

            # EEVEE only renders a transparent background in the (rendered) viewport if
            # the scene's film is transparent. Borrow that setting while sending.
            if guivars.backgroundTransparent:
                _film_transparent_acquire(dbID, myScene)

            # quickly open the to be rendered scene and layer to avoid a crash of blender
            _prime_scene(bpy.context.window, myScene, myLayer)

            # collect all the arguments to pass to the draw handler
            args = (camera.name, cameraObject.name, space, state, fbSender)

            if guivars.render_without_viewport and guivars.streaming_type == 'SPOUT':
                # experimental: render from a timer instead of from the viewport's draw handler.
                # None marks the sender as running (there is no draw handler to keep).
                db_drawHandle[dbID] = None
                db_timerCaptures[dbID] = (camera.name, cameraObject.name, state, fbSender)
                timer = functools.partial(_capture_timer, dbID)
                bpy.app.timers.register(timer, first_interval=_frame_interval(myScene))
                db_redrawTimers[dbID] = timer
            else:
                # instantiate the draw handler,
                # using the texshare_capture function defined above
                db_drawHandle[dbID] = bpy.types.SpaceView3D.draw_handler_add(texshare_capture, args, 'WINDOW', 'POST_PIXEL')

                # the draw handler only runs when a viewport redraws. For Spout / Syphon the
                # steady stream is done by forcing redraws at the stream rate.
                if guivars.steady_stream and guivars.streaming_type == 'SPOUT':
                    timer = functools.partial(_redraw_timer, dbID)
                    bpy.app.timers.register(timer, first_interval=_frame_interval(myScene))
                    db_redrawTimers[dbID] = timer

        except Exception as e:
            print(f"TextureSharing: could not start sending: {e}")
            _teardown_sender(dbID)
            guivars["enable"] = 0
            return

        # store the database ID again inside the settings
        guivars.dbID = dbID

    # if streaming has been disabled and my ID is still stored in the db
    elif guivars.enable == 0 and dbID in db_drawHandle:
        _teardown_sender(dbID)
        guivars.dbID = "off"


# called when the scene or layer property is changed. Only does something while sending.
def texshare_scene_changed(self, context):
    dbID = self.dbID
    if dbID not in db_drawHandle:
        return

    scene = bpy.data.scenes.get(self.scene)
    if scene is None or len(scene.view_layers) == 0:
        return

    layer = scene.view_layers.get(self.layer)
    if layer is None:
        # the new scene has no layer of that name: use its first one
        layer = scene.view_layers[0]
        self["layer"] = layer.name

    log.info(f"TextureSharing: scene changed to '{scene.name}', layer '{layer.name}'")

    # a scene that was never shown in a window has to be opened once, see texshare_send
    _prime_scene(context.window, scene, layer)

    # transparency: hand the previous scene's film setting back, take the new one's
    _film_transparent_release(dbID)
    if self.backgroundTransparent:
        _film_transparent_acquire(dbID, scene)


#######################################
#  Receiving                          #
#######################################

def _receiver_timer(fb_client, scene_name, dbID):
    # Look the settings item up on every call. Holding on to the item itself is not
    # safe: adding or removing receivers moves the items in memory.
    scene = bpy.data.scenes.get(scene_name)
    item = None
    if scene is not None:
        for candidate in scene.TEXS_imgs:
            if candidate.dbID == dbID:
                item = candidate
                break
    if item is None or item.enable != 1 or item.texs_image is None:
        return None
    return fb_client.timer_call(item)

# main function called when the share receive 'enable' property is changed
def texshare_receive(self, context):
    guivars = self

    # my database ID
    dbID = guivars.dbID

    # if streaming has been enabled and no id has yet been stored in the db
    if guivars.enable == 1 and dbID not in db_writeTimerHandle:

        # first we create a unique identifier for the reference db dicts
        dbID = str(uuid.uuid1())

        server = guivars.texs_server
        stream_type = guivars.streaming_type

        try:
            # create a new receiver instance
            fb_client = FrameBufferSharingClient.create(server, stream_type)
            fb_client.setup(fb_directories.get(stream_type).get_servers())
        except Exception as e:
            print(f"TextureSharing: could not start receiving: {e}")
            guivars["enable"] = 0
            return

        # store the database ID before the timer starts looking for it
        guivars.dbID = dbID

        # register the method to dirty the image
        timer_call = functools.partial(_receiver_timer, fb_client, self.id_data.name, dbID)
        bpy.app.timers.register(timer_call)

        # store the references inside the db-dicts
        db_writeTimerHandle[dbID] = timer_call
        db_clientInstances[dbID] = fb_client

    # if streaming has been disabled and my ID is still stored in the db
    elif guivars.enable == 0 and dbID in db_writeTimerHandle:
        _teardown_receiver(dbID)
        guivars.dbID = "off"


class TEXS_OT_ItemCreate(bpy.types.Operator):
    """Create new texture receiver"""
    bl_idname = "textureshare.createitem"
    bl_label = "Create"
    bl_options = {'REGISTER', 'UNDO'}

    type : bpy.props.StringProperty()
    server: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        new_item = context.scene.TEXS_imgs.add()

        new_item.streaming_type = self.type
        if self.type == 'SPOUT':
            new_item.name = "SpoutReceiver"
        if self.type == 'NDI':
            new_item.name = "NDIReceiver"
        if self.type == 'OMT':
            new_item.name = "OMTReceiver"
        new_item.texs_server = self.server

        # receive straight into an image named after the sender, so there is nothing to set up
        image_name = self.server or new_item.name
        image = bpy.data.images.get(image_name)
        if image is None:
            image = bpy.data.images.new(image_name, 1920, 1080, alpha=True)
        new_item.texs_image = image

        # Resolume and most Spout senders arrive upside down
        from sys import platform as _platform
        new_item.is_flipped = self.type == 'SPOUT' and _platform.startswith("win")

        return {'FINISHED'}

#######################################
#   Delete TEXS Settings              #
#######################################

class TEXS_OT_ItemDelete(bpy.types.Operator):
    """Delete this texture receiver"""
    bl_idname = "textureshare.deleteitem"
    bl_label = "Delete"
    bl_options = {'REGISTER', 'UNDO'}

    index : bpy.props.IntProperty(default=0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        items = context.scene.TEXS_imgs
        if 0 <= self.index < len(items):
            # a running receiver must be stopped first, or it would keep running with no UI to stop it
            _teardown_receiver(items[self.index].dbID)
            items.remove(self.index)
        return {'FINISHED'}

#######################################
#   APPLY RECEIVER TO OBJECTS         #
#######################################

def receiver_stats(item):
    """The running client of a receiver item (has .path and .fps for Spout), or None."""
    return db_clientInstances.get(item.dbID)

def _receiver_material(image):
    """A material that shows the image exactly as received: UV Map -> Image -> Emission."""
    name = f"Receive: {image.name}"
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        mat.use_nodes = True
    except Exception:
        pass
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    uv = nodes.new("ShaderNodeUVMap")
    uv.location = (-600, 0)
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (-380, 0)
    emission = nodes.new("ShaderNodeEmission")
    emission.location = (-60, 0)
    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (160, 0)
    links.new(uv.outputs["UV"], tex.inputs["Vector"])
    links.new(tex.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs["Emission"], out.inputs["Surface"])
    return mat

class TEXS_OT_ItemApply(bpy.types.Operator):
    """Show this receiver's image on the selected objects through their UV map (replaces their active material)"""
    bl_idname = "textureshare.applyitem"
    bl_label = "Apply to selected objects"
    bl_options = {'REGISTER', 'UNDO'}

    index : bpy.props.IntProperty(default=0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and any(o.type == 'MESH' for o in context.selected_objects)

    def execute(self, context):
        items = context.scene.TEXS_imgs
        if not (0 <= self.index < len(items)) or items[self.index].texs_image is None:
            self.report({'ERROR'}, "This receiver has no image")
            return {'CANCELLED'}
        image = items[self.index].texs_image
        mat = _receiver_material(image)
        done, no_uv = 0, []
        for ob in context.selected_objects:
            if ob.type != 'MESH':
                continue
            if not ob.data.uv_layers:
                no_uv.append(ob.name)
            if ob.material_slots:
                ob.material_slots[ob.active_material_index].material = mat
            else:
                ob.data.materials.append(mat)
            done += 1
        # show the same image in the Image/UV editors, so the UVs can be checked against it
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == 'IMAGE_EDITOR':
                    area.spaces.active.image = image
        msg = f"Showing '{image.name}' on {done} object(s)"
        if no_uv:
            self.report({'WARNING'}, msg + f". No UV map on: {', '.join(no_uv)}")
        else:
            self.report({'INFO'}, msg)
        return {'FINISHED'}

#######################################
#   LIVE VIEW IN THE IMAGE/UV EDITOR  #
#######################################
# GPU receive writes frames straight into the image's GPU texture. The Image/UV
# editor draws its own copy made from the CPU pixels, so it would sit still.
# While a receiver runs on the GPU, draw its live texture over the editor's copy,
# then draw the UV edges again so they stay visible.

import bmesh
from gpu_extras.batch import batch_for_shader

_live_view_handle = None
_live_shader = None
_uv_cache = {"time": 0.0, "lines": []}
UV_REFRESH_SECONDS = 0.1

def _live_view_shader():
    global _live_shader
    if _live_shader is None:
        iface = gpu.types.GPUStageInterfaceInfo("texs_live_iface")
        iface.smooth('VEC2', "uv")
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('MAT4', "ModelViewProjectionMatrix")
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(iface)
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source(
            "void main() { uv = texCoord;"
            " gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0); }")
        # the texture is sampled as linear light; the editor expects display (sRGB) values
        info.fragment_source(
            "vec3 to_srgb(vec3 c) { return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055,"
            " step(vec3(0.0031308), c)); }"
            " void main() { vec4 t = texture(image, uv); fragColor = vec4(to_srgb(t.rgb), 1.0); }")
        _live_shader = gpu.shader.create_from_info(info)
        del iface, info
    return _live_shader

def _gpu_receiving_image_names():
    names = set()
    scene = bpy.context.scene
    for item in getattr(scene, "TEXS_imgs", []):
        if item.enable and item.texs_image is not None:
            client = db_clientInstances.get(item.dbID)
            if getattr(client, "path", "") == "GPU":
                names.add(item.texs_image.name)
    return names

def _uv_edge_lines(context):
    now = time.perf_counter()
    if now - _uv_cache["time"] < UV_REFRESH_SECONDS:
        return _uv_cache["lines"]
    lines = []
    sync = context.scene.tool_settings.use_uv_select_sync
    for ob in context.objects_in_mode_unique_data:
        if ob.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(ob.data)
        uv = bm.loops.layers.uv.active
        if uv is None:
            continue
        for face in bm.faces:
            if face.hide or not (sync or face.select):
                continue
            loops = face.loops
            n = len(loops)
            for i in range(n):
                a = loops[i][uv].uv
                b = loops[(i + 1) % n][uv].uv
                lines.append((a.x, a.y))
                lines.append((b.x, b.y))
    _uv_cache["time"], _uv_cache["lines"] = now, lines
    return lines

def _draw_live_view():
    context = bpy.context
    space = context.space_data
    image = getattr(space, "image", None)
    if image is None or image.name not in _gpu_receiving_image_names():
        return
    try:
        texture = gpu.texture.from_image(image)
    except Exception:
        return
    mvp = gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
    shader = _live_view_shader()
    quad = ((0, 0), (1, 0), (1, 1), (0, 1))
    batch = batch_for_shader(shader, 'TRI_FAN', {"pos": quad, "texCoord": quad})
    shader.bind()
    shader.uniform_float("ModelViewProjectionMatrix", mvp)
    shader.uniform_sampler("image", texture)
    batch.draw(shader)

    # our picture covers Blender's UV overlay, so draw the UV edges again
    if context.mode == 'EDIT_MESH' and space.mode == 'UV':
        lines = _uv_edge_lines(context)
        if lines:
            line_shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            line_batch = batch_for_shader(line_shader, 'LINES', {"pos": lines})
            gpu.state.blend_set('ALPHA')
            gpu.state.line_width_set(1.5)
            line_shader.bind()
            line_shader.uniform_float("color", (0.05, 0.05, 0.05, 0.9))
            line_batch.draw(line_shader)
            gpu.state.line_width_set(1.0)
            gpu.state.blend_set('NONE')

def _live_view_register():
    global _live_view_handle
    if _live_view_handle is None:
        _live_view_handle = bpy.types.SpaceImageEditor.draw_handler_add(
            _draw_live_view, (), 'WINDOW', 'POST_VIEW')

def _live_view_unregister():
    global _live_view_handle
    if _live_view_handle is not None:
        bpy.types.SpaceImageEditor.draw_handler_remove(_live_view_handle, 'WINDOW')
        _live_view_handle = None

#######################################
#   UPDATE TEXS DIRECTORY             #
#######################################

class TEXS_OT_DirUpdate(bpy.types.Operator):
    """update frame share directory"""
    bl_idname = "textureshare.directoryupdate"
    bl_label = "Update"

    type : bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        for key, value in fb_directories.items():
            if self.type == key:
                value.update()
        return {'FINISHED'}

#######################################
#   SWITCH SCENE WHILE SENDING        #
#######################################

def _natural_key(name):
    # "Scene2" before "Scene10"
    return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', name.lower())]

def scene_names():
    """The scenes that can be switched between, in a stable order (the order shown in the panel)."""
    return sorted((s.name for s in bpy.data.scenes), key=_natural_key)

# Numeric ways to pick the scene, for things that can only write numbers into a
# property (MIDI / OSC routes, drivers, animation). They are used as the get/set
# functions of the camera settings properties scene_number and scene_select.

def scene_number_get(settings):
    names = scene_names()
    return names.index(settings.scene) + 1 if settings.scene in names else 0

def scene_number_set(settings, value):
    """1 = first scene, 2 = second, ... Too large a number picks the last scene, 0 changes nothing."""
    names = scene_names()
    if not names or value != value or value < 1:   # no scenes, NaN, or 0
        return
    target = names[int(round(min(value, len(names)))) - 1]
    if target != settings.scene:   # a knob sends many values, only act when the scene really changes
        settings.scene = target

def scene_select_get(settings):
    names = scene_names()
    if settings.scene not in names:
        return 0.0
    return (names.index(settings.scene) + 0.5) / len(names)

def scene_select_set(settings, value):
    """0 to 1 is divided evenly between all scenes, so a fader or knob always covers every scene."""
    names = scene_names()
    if not names or value != value:   # no scenes, or NaN
        return
    index = min(max(int(value * len(names)), 0), len(names) - 1)
    target = names[index]
    if target != settings.scene:
        settings.scene = target

def _target_cameras(context, camera_name):
    """Camera datablocks to switch: the named one, else all that are sending, else the active one."""
    names = []
    if camera_name:
        names = [camera_name]
    else:
        for name in db_senderCameras.values():
            if name not in names:
                names.append(name)
        if not names:
            active = getattr(context, "camera", None)
            if active is None and context.object is not None and context.object.type == 'CAMERA':
                active = context.object.data
            if active is not None:
                names = [active.name]
    cameras = [bpy.data.cameras.get(n) for n in names]
    return [c for c in cameras if c is not None and hasattr(c, "TEXS_share")]

def _switch_scene(operator, context, chooser):
    cameras = _target_cameras(context, operator.camera)
    if not cameras:
        operator.report({'WARNING'}, "TextureSharing: no camera to switch the scene for")
        return {'CANCELLED'}
    if len(bpy.data.scenes) == 0:
        return {'CANCELLED'}
    for camera in cameras:
        settings = camera.TEXS_share
        new_scene = chooser(settings.scene)
        if new_scene is not None and new_scene != settings.scene:
            # while sending, this fires texshare_scene_changed
            settings.scene = new_scene
    return {'FINISHED'}

def _step(current, step):
    names = scene_names()
    index = names.index(current) if current in names else (-1 if step > 0 else 0)
    return names[(index + step) % len(names)]

class TEXS_OT_SceneNext(bpy.types.Operator):
    """Switch the scene that is sent to the next scene"""
    bl_idname = "textureshare.scene_next"
    bl_label = "Next Scene"

    camera : bpy.props.StringProperty(name="Camera", description="Camera data to switch. Empty: all that are sending", default="")

    def execute(self, context):
        return _switch_scene(self, context, lambda current: _step(current, 1))

class TEXS_OT_ScenePrevious(bpy.types.Operator):
    """Switch the scene that is sent to the previous scene"""
    bl_idname = "textureshare.scene_previous"
    bl_label = "Previous Scene"

    camera : bpy.props.StringProperty(name="Camera", description="Camera data to switch. Empty: all that are sending", default="")

    def execute(self, context):
        return _switch_scene(self, context, lambda current: _step(current, -1))

class TEXS_OT_SceneSet(bpy.types.Operator):
    """Switch the scene that is sent to a specific scene, by name or by number"""
    bl_idname = "textureshare.scene_set"
    bl_label = "Set Scene"

    scene : bpy.props.StringProperty(name="Scene", description="Name of the scene", default="")
    index : bpy.props.IntProperty(name="Number", description="Number of the scene in the list (1 = first). Used if no name is given", default=0, min=0)
    camera : bpy.props.StringProperty(name="Camera", description="Camera data to switch. Empty: all that are sending", default="")

    def execute(self, context):
        names = scene_names()
        if self.scene:
            target = self.scene
        elif 1 <= self.index <= len(names):
            target = names[self.index - 1]
        else:
            target = None
        if target is None or target not in names:
            self.report({'WARNING'}, "TextureSharing: that scene does not exist")
            return {'CANCELLED'}
        return _switch_scene(self, context, lambda current: target)

op_classes = (
    TEXS_OT_ItemCreate,
    TEXS_OT_ItemDelete,
    TEXS_OT_ItemApply,
    TEXS_OT_DirUpdate,
    TEXS_OT_SceneNext,
    TEXS_OT_ScenePrevious,
    TEXS_OT_SceneSet,
)

def register():
    for cls in op_classes:
        bpy.utils.register_class(cls)

    for key, value in fb_directories.items():
        value.register()

    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)

    _live_view_register()

def unregister():
    # stop everything that is still running, otherwise draw handlers and
    # timers would outlive the addon
    cleanup_all()
    _live_view_unregister()

    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)

    for cls in reversed(op_classes):
        bpy.utils.unregister_class(cls)

    for key, value in fb_directories.items():
        value.unregister()
