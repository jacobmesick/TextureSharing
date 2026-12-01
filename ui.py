import bpy
from bpy.types import Panel
from sys import platform
import textwrap
from . import operators

# helper method to render long texts in multiple lines inside a GUI panel
def _label_multiline(context, text, parent):
    chars = int(context.region.width / 7)   # 7 pix on 1 character
    wrapper = textwrap.TextWrapper(width=chars)
    text_lines = wrapper.wrap(text=text)
    for text_line in text_lines:
        parent.label(text=text_line)

# Read-only string property
def get_server_name():
    data = bpy.context.scene.TEXS_servers
    return data

class CameraButtonsPanel:
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"

    @classmethod
    def poll(cls, context):
        engine = context.engine
        return context.camera and (engine in cls.COMPAT_ENGINES)

class TEXS_PT_camera_texshare( CameraButtonsPanel, Panel ):
    bl_label = "Share Texture"
    bl_options = {'DEFAULT_CLOSED'}
    COMPAT_ENGINES = {'BLENDER_RENDER', 'BLENDER_EEVEE', 'BLENDER_WORKBENCH', 'CYCLES', 'BLENDER_EEVEE_NEXT'}

    def draw_header(self, context):
        camera = context.camera
        settings = camera.TEXS_share
        
        if settings.streaming_type != '':
            self.layout.prop(settings, "enable", text="")
            
    def draw(self, context):
        layout = self.layout
        ob = context.object
        camera = context.camera
        settings = camera.TEXS_share

        layout.use_property_split = True

        if settings.streaming_type == '' or settings.streaming_type == None:
            row = layout.row(align=True)
            row.label(text='Addon TextureSharing misses libraries', text_ctxt='', translate=True, icon='ERROR', icon_value=0)
        else:
            # Settings that are only used when sending starts are locked (greyed out)
            # while sending. Everything else can be changed live and stays active.
            streaming = bool(settings.enable)

            row = layout.row(align=True)
            row.enabled = not streaming
            row.prop(settings, "streaming_type", text="Streaming Type")

            row = layout.row(align=True)
            row.enabled = not streaming
            row.prop(ob.data, "name", text="Sender name")

            row = layout.row(align=True)
            row.enabled = not streaming
            row.prop(settings, "backgroundTransparent", text="Transparency")

            row = layout.row(align=True)
            row.prop(settings, "applyColorManagmentSettings", text="Apply color managment")

            row = layout.row(align=True)
            row.prop(settings, "isflipped", text="Flip texture")

            row = layout.row(align=True)
            row.prop(settings, "preview", text="Show Preview")

            row = layout.row(align=True)
            row.enabled = not streaming
            row.prop(settings, "steady_stream", text="Steady stream")

            row = layout.row(align=True)
            row.prop(settings, "stream_fps", text="Stream FPS (0 = scene)")

            if settings.streaming_type == 'SPOUT':
                row = layout.row(align=True)
                row.enabled = not streaming
                row.prop(settings, "render_without_viewport", text="Render without viewport (experimental)")

            if settings.streaming_type == 'SPOUT' and platform.startswith("win"):
                row = layout.row(align=True)
                row.prop(settings, "gpu_send", text="GPU send (OpenGL only)")
                row = layout.row(align=True)
                row.prop(settings, "send_frame_info", text="Send frame info")

            row = layout.row(align=True)
            row.prop(settings, "print_timing", text="Print timing in console")

            # live status of a running Spout sender
            stats = operators.sender_stats(settings) if streaming else None
            if stats is not None:
                box = layout.box()
                col = box.column(align=True)
                target = settings.stream_fps if settings.stream_fps > 0 else None
                if target is None:
                    scene_data = bpy.data.scenes.get(settings.scene)
                    if scene_data is not None:
                        target = round(scene_data.render.fps / (scene_data.render.fps_base or 1.0), 2)
                col.label(text=f"Sending {stats.fps:.1f} fps (target {target})", icon='PLAY')
                col.label(text=f"Path: {stats.path}  |  Spout: {stats.share_mode}")
                col.label(text=f"Send {stats.last_send_ms:.1f} ms  |  late frames {stats.late_frames}")
                col.label(text=f"Spout frame {stats.spout_frame}")
                if settings.stream_fps == 0 and target is not None and target < 30:
                    col.label(text="Stream FPS is 0, so the scene rate is used", icon='INFO')

            col = layout.column()

            sub = col.column(align=True)
            sub.prop(settings, "capture_width", slider=True)
            sub.prop(settings, "capture_height", slider=True)

            row = layout.row(align=True)
            row.enabled = not streaming
            row.prop_search(settings,'workspace',bpy.data,'workspaces',text='Shading')

            col = layout.column()

            sub = col.column(align=True)
            sub.prop_search(settings,'scene',bpy.data,'scenes',text='Scene')
            scene_data = bpy.data.scenes.get(settings.scene)
            if scene_data is not None:
                sub.prop_search(settings,'layer',scene_data,'view_layers',text='Layer')
            else:
                sub.label(text="Scene not found", icon='ERROR')

            # numeric versions of the scene choice, for MIDI / OSC routes
            # (right-click a field -> Copy Data Path)
            sub.separator()
            sub.prop(settings, "scene_number", text="Scene number")
            sub.prop(settings, "scene_select", text="Scene select", slider=True)

            # quick switching, also usable while sending
            sub.separator()
            row = sub.row(align=True)
            op = row.operator("textureshare.scene_previous", text="Previous", icon='TRIA_LEFT')
            op.camera = camera.name
            op = row.operator("textureshare.scene_next", text="Next", icon='TRIA_RIGHT')
            op.camera = camera.name
            scene_col = sub.column(align=True)
            for number, scene_name in enumerate(operators.scene_names(), 1):
                op = scene_col.operator("textureshare.scene_set", text=f"{number}   {scene_name}",
                                        depress=(scene_name == settings.scene))
                op.scene = scene_name
                op.camera = camera.name


#######################################
#  TEXSHARE RX PANEL                  #
#######################################

class TEXS_PT_Receiving(bpy.types.Panel):
    bl_category = "Share Texture"
    bl_label = "Receive Textures"
    bl_space_type = "IMAGE_EDITOR"
    bl_region_type = "UI"

    def draw(self, context):
        layout = self.layout
        texture_type = context.scene.TEXS_streaming_type
        
        generate = layout.column()

        if texture_type.streaming_type == '' or texture_type.streaming_type == None:
            gen_type = generate.row(align=True)
            gen_type.label(text='Addon TextureSharing misses libraries', text_ctxt='', translate=True, icon='ERROR', icon_value=0)
        else:
            gen_type = generate.row(align=True)
            gen_type.prop(texture_type, 'streaming_type', text='Type')

            dataSplit = generate.split(factor = 0.7)

            gen_server = dataSplit.column(align = True)
            gen_server.prop(context.scene, "TEXS_servers", text='')

            gen_refresh = dataSplit.column(align = True)
            gen_refresh.operator("textureshare.directoryupdate", text='Update').type = texture_type.streaming_type

            selected_server = context.scene.TEXS_servers

            if selected_server != "OFF":
                gen_create = generate.row(align = True)
                create =gen_create.operator("textureshare.createitem", icon='PRESET_NEW', text='Create new texture receiver')
                create.type = texture_type.streaming_type
                create.server = get_server_name()

            col = layout.column()

            index = 0
            for item in bpy.context.scene.TEXS_imgs:
                col_box = col.column()
                box = col_box.box()
                #box.enabled = not envars.isServerRunning
                colsub = box.column()
                row = colsub.row(align=True)

                row.prop(item, "ui_expanded", text = "", 
                            icon='DISCLOSURE_TRI_DOWN' if item.ui_expanded else 'DISCLOSURE_TRI_RIGHT', 
                            emboss = False)

                sub1 = row.row()

                if item.texs_server != "OFF" and item.texs_image != None:
                    sub1.prop(item, "enable", text = "", 
                            icon='CHECKBOX_HLT' if item.enable else 'CHECKBOX_DEHLT', 
                            emboss = False)
                
                    sub1.label(icon='IMPORT')
                    sub2 = row.row()
                    sub2.label(text=item.texs_server)

                else:
                    sub2 = row.row()
                    sub2.label(text="image required", icon='ERROR')

                            
                if not item.enable:
                    subsub = sub2.row(align=True)
                    subsub.operator("textureshare.deleteitem", icon='PANEL_CLOSE', text = "").index = index

                if item.ui_expanded:
                    dataColumn = colsub.column(align=True)

                    # the image the frames go into (picked before starting)
                    image_row = dataColumn.row(align=True)
                    image_row.enabled = not item.enable
                    image_row.prop(item, 'texs_image', text='Image')

                    # live status while receiving
                    client = operators.receiver_stats(item) if item.enable else None
                    if client is not None and hasattr(client, "fps"):
                        dataColumn.label(text=f"Receiving {client.fps:.0f} fps  |  {client.path}", icon='PLAY')

                    if item.texs_image is not None:
                        apply = dataColumn.operator("textureshare.applyitem", icon='MATERIAL',
                                                    text='Apply to selected objects')
                        apply.index = index

                    # can be changed while receiving
                    options = dataColumn.column(align=True)
                    options.separator()
                    options.prop(item, 'is_flipped', text='Flip vertically')
                    if item.streaming_type == 'SPOUT' and platform.startswith("win"):
                        options.prop(item, 'gpu_receive', text='GPU receive (OpenGL only)')

                index = index + 1


classes = (
    TEXS_PT_camera_texshare,
    TEXS_PT_Receiving
)

def register():
    bpy.utils.register_class(TEXS_PT_camera_texshare)
    bpy.utils.register_class(TEXS_PT_Receiving)
    #if platform.startswith("darwin"):
    #    bpy.utils.register_class(TEXS_PT_Receiving)


def unregister():
    bpy.utils.unregister_class(TEXS_PT_camera_texshare)
    bpy.utils.unregister_class(TEXS_PT_Receiving)
    #if platform.startswith("darwin"):
    #    bpy.utils.unregister_class(TEXS_PT_Receiving)

