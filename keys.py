from typing import Any
import bpy
from . import operators

streamingTypeItems = set()

def add_streaming_type_ndi(items):
    items.add(("NDI", "NDI", "Use NDI for streaming", "NONE", 1))

def add_streaming_type_omt(items):
    items.add(("OMT", "OMT", "Use Open Media Transport (OMT) for streaming", "NONE", 2))

def add_streaming_type_spout(items):
    items.add(("SPOUT", "Spout / Syphon", "Use Spout (for Windows) or Syphon (for OSX) for streaming", "NONE", 0))



class TEXS_PG_image_texshare_streaming_type(bpy.types.PropertyGroup):
    # Define a StringProperty for the filepath
    streaming_type : bpy.props.EnumProperty(
        name = "stream type", 
        items = streamingTypeItems
    )

class TEXS_PG_image_texshare_settings(bpy.types.PropertyGroup):
    #key_path = bpy.props.StringProperty(name="Key", default="Unknown")
    enable : bpy.props.BoolProperty(
        name="Enable", 
        description = "Enables texture sharing", 
        default=False,
        update=operators.texshare_receive
    )
    has_started : bpy.props.BoolProperty(
        name = "hasstarted",
        default = 0,
        description = "Inidicates if sharing has been activated"
    )
    is_running : bpy.props.BoolProperty(
        name = "isrunning",
        default = 0,
        description = "Inidicates if sharing is active"
    )
    is_flipped : bpy.props.BoolProperty(
        name = "isflipped",
        default = 0,
        description = "Flip the incoming picture vertically (Resolume and most Spout senders need this on). Can be changed while receiving"
    )
    gpu_receive : bpy.props.BoolProperty(
        name = "GPU receive",
        default = True,
        description = "Spout only, OpenGL backend only. Copy each frame straight into the image on the GPU instead of through the CPU. Much faster. Falls back to CPU by itself if it does not work"
    )   
    name : bpy.props.StringProperty(
        name="Name", 
        default="TextureReceiver"
    )
    texs_server : bpy.props.StringProperty(
        name = "Server", 
        default="Unkown"
    )
    texs_image : bpy.props.PointerProperty(
        name="Image", 
        type=bpy.types.Image
    )
    ui_expanded : bpy.props.BoolProperty(
        name="Expanded", 
        default=True
    )
    dbID : bpy.props.StringProperty(
        name ="database ID",
        default= "off",
        description = "referenceID for database"
    )
    streaming_type : bpy.props.StringProperty(
        name = "streaming_type", 
        default = "SPOUT", 
        description = "streaming type"
    )
    refresh_rate : bpy.props.IntProperty(
        name = "frame_refresh_rate",
        default = 100,
        description = "No longer used: frames are picked up as soon as the sender produces them. Kept so older files still load"
    )

class TEXS_PG_camera_texshare_settings(bpy.types.PropertyGroup):
    streaming_type : bpy.props.EnumProperty(
        name = "streaming_type", 
        items = streamingTypeItems
    )
    enable : bpy.props.BoolProperty(
        name = "enable",
        default = 0,
        description = "Enables texture sharing", 
        update=operators.texshare_send
    )
    hasstarted : bpy.props.BoolProperty(
        name = "hasstarted",
        default = 0,
        description = "Inidicates if sharing has been activated"
    )
    isrunning : bpy.props.BoolProperty(
        name = "isrunning",
        default = 0,
        description = "Inidicates if sharing is active"
    )
    isflipped : bpy.props.BoolProperty(
        name = "isflipped",
        default = 0,
        description = "Flips the outgoing texture when sharing is active"
    )
    backgroundTransparent : bpy.props.BoolProperty(
        name = "backgroundTransparent",
        default = 1,
        description = "Renders the background transparent"
    )
    applyColorManagmentSettings : bpy.props.BoolProperty(
        name = "applyColorManagmentSettings",
        default = 1,
        description = "Applies the current scene color management settings"
    )
    capture_width : bpy.props.IntProperty(
        name = "Capture width",
        default = 1280,
        min = 16,
        max = 16384,
        description = "Capture resolution width in pixels"
    )
    capture_height : bpy.props.IntProperty(
        name = "Capture hight",
        default = 720,
        min = 16,
        max = 16384,
        description = "Capture resolution height in pixels"
    )
    dbID : bpy.props.StringProperty(
        name ="database ID",
        default= "off",
        description = "referenceID for database"
    )
    workspace : bpy.props.StringProperty(
        name ="workspace",
        default= "Layout",
        description = "Workspace from which to use the Overlay and Shading properties"
    )
    scene : bpy.props.StringProperty(
        name ="scene",
        default= "Scene",
        description = "Scene to render (can be changed while sending)",
        update=operators.texshare_scene_changed
    )
    layer : bpy.props.StringProperty(
        name ="layer",
        default= "ViewLayer",
        description = "Layer in Scene to render (can be changed while sending)",
        update=operators.texshare_scene_changed
    )
    # A float (shown without decimals) on purpose: routes write decimal values
    # (e.g. 2.51) and Blender rejects those for whole-number properties.
    render_without_viewport : bpy.props.BoolProperty(
        name = "Render without viewport",
        default = False,
        description = "EXPERIMENTAL, Spout only. Render the frames from a timer instead of when a 3D viewport redraws, so the viewport does not draw the scene a second time. Always streams at the Stream FPS rate. The preview is not available. Only change before starting",
    )
    stream_fps : bpy.props.IntProperty(
        name = "Stream FPS",
        default = 0,
        min = 0,
        max = 240,
        description = "Frame rate of the steady stream for Spout/Syphon. 0 uses the scene frame rate. Can be changed while sending",
    )
    gpu_send : bpy.props.BoolProperty(
        name = "GPU send",
        default = False,
        description = "Spout only, OpenGL backend only. Hand the frame to Spout directly on the GPU instead of reading it back to the CPU first. Falls back to the read-back path by itself if it does not work. Can be changed while sending. If the image is upside down in this mode, toggle Flip texture",
    )
    send_frame_info : bpy.props.BoolProperty(
        name = "Send frame info",
        default = False,
        description = "Spout only. Writes frame number, time, fps, size, scene and layer as text into a shared memory buffer named after the sender, for receivers that read Spout memory buffers. Can be changed while sending",
    )
    print_timing : bpy.props.BoolProperty(
        name = "Print timing",
        default = False,
        description = "Print the achieved frame rate and where the time goes to the system console every 5 seconds",
    )
    scene_number : bpy.props.FloatProperty(
        name = "Scene number",
        default = 0.0,
        min = 0.0,
        max = 1000.0,
        precision = 0,
        step = 100,
        description = "Pick the scene to send by its number in the list (1 = first). Decimals are rounded, 0 does nothing. Meant to be driven by a MIDI/OSC route",
        get = lambda self: float(operators.scene_number_get(self)),
        set = lambda self, value: operators.scene_number_set(self, value)
    )
    scene_select : bpy.props.FloatProperty(
        name = "Scene select",
        default = 0.0,
        min = 0.0,
        max = 1.0,
        description = "Pick the scene to send by position, 0 to 1 divided evenly between all scenes. Meant to be driven by a MIDI/OSC route",
        get = lambda self: operators.scene_select_get(self),
        set = lambda self, value: operators.scene_select_set(self, value)
    )
    preview : bpy.props.BoolProperty(
        name ="Preview",
        default= 0,
        description = "Show preview of shared texture inside viewport"
    )
    steady_stream : bpy.props.BoolProperty(
        name ="Steady stream",
        default= 1,
        description = "Keep sending at the scene frame rate while the viewport is idle (NDI and OMT resend the last frame, Spout and Syphon force viewport redraws)"
    )


key_classes = (
    TEXS_PG_image_texshare_settings,
    TEXS_PG_camera_texshare_settings,
    TEXS_PG_image_texshare_streaming_type
)

def register():
    for cls in key_classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.TEXS_streaming_type = bpy.props.PointerProperty(type=TEXS_PG_image_texshare_streaming_type)
    bpy.types.Scene.TEXS_imgs = bpy.props.CollectionProperty(type=TEXS_PG_image_texshare_settings)
    bpy.types.Camera.TEXS_share = bpy.props.PointerProperty(type=TEXS_PG_camera_texshare_settings)
    
def unregister():
    for cls in reversed(key_classes):
        bpy.utils.unregister_class(cls) 
    
    del bpy.types.Scene.TEXS_imgs
    del bpy.types.Scene.TEXS_streaming_type
    del bpy.types.Camera.TEXS_share
    

