# Texture sharing addon for Blender 5.x upwards: live-visuals fork

> **This is a fork of [maybites/TextureSharing](https://github.com/maybites/TextureSharing)** by Martin Froehlich, tuned for live visuals on **Blender 5.3, Windows, Spout**. All credit for the add-on goes to the original project; the changes here are being offered back upstream ([issue #69](https://github.com/maybites/TextureSharing/issues/69)). For the official version, use the original repository.
>
> **How this fork was made:** by Jacob Mesick working together with **Claude**, Anthropic's AI assistant. Jacob set the goals, tested everything live in Blender, Resolume, Synesthesia, VS2 and over NDI/OMT, and decided what to share; Claude wrote and debugged most of the code with him. Commits made this way carry a `Co-Authored-By: Claude` line.

## What's different in this fork (v9.3.1)

**Receiving Spout**
- **GPU receive, 60 fps:** frames are copied GPU-to-GPU straight into the Blender image (OpenGL backend). Falls back to the CPU path by itself if that doesn't work.
- **Frame pacing:** only new frames are uploaded, so no duplicate or stuttering frames. Works with senders that count frames (Resolume, VS2) and those that don't (Synesthesia).
- **Any resolution:** e.g. 2048x2048 dome masters, and the sender can change size while receiving.
- **Live view in the Image/UV editor** while receiving on the GPU, with the UV edges drawn on top.
- **Simpler receive panel:** pick a sender, press *Create new texture receiver*, tick it on. The image is created and named for you, Flip is on by default.
- **Apply to selected objects:** one click gives the selected objects a material that shows the received image through their UV map (UV Map -> Image -> Emission).

**Receiving NDI and OMT** (v9.3.1): about 2 fps before, now ~53 fps (NDI) and ~41 fps (OMT) at 1920x1080. Faster upload path shared by both, new frames only, right way up by default (Flip vertically turns it over), NDI receivers now disconnect cleanly.

**Sending** (camera panel): GPU send (OpenGL), render without viewport, Stream FPS, frame info over Spout memory buffers, scene number/select properties for MIDI/OSC routes, live send stats, quiet console option.

## Install this fork (testers)

1. Download **`TextureSharing.zip`** from the [Releases page](https://github.com/jacobmesick/TextureSharing/releases) of this fork. *(Don't use GitHub's green "Code -> Download ZIP" button: Blender can't load the folder name it creates.)*
2. If an older TextureSharing is installed, disable and remove it first, then restart Blender.
3. Blender -> Edit -> Preferences -> Add-ons -> the arrow at the top right -> **Install from Disk** -> pick the zip -> enable **TextureSharing**.
4. In the add-on's preferences, press the button to install the **SpoutGL** library (once), then disable and re-enable the add-on.
5. For the GPU paths, Blender must use the **OpenGL** backend: Preferences -> System -> Backend -> OpenGL (restart Blender).

**Receiving:** Image Editor / UV Editor -> sidebar (N) -> *Share Texture* tab -> pick your sender -> *Update* if it isn't listed -> *Create new texture receiver* -> tick the checkbox. For colors that match the source, use Render Properties -> Color Management -> View Transform **Standard**.

**Receiving OMT from Resolume (or any app without built-in OMT):** Resolume has no OMT output of its own, so a bridge has to translate its Spout output into OMT: leadedge's free [Spout to OMT](https://leadedge.github.io/) app. **Keep Spout to OMT running the whole time**, or Blender has nothing to receive. It keeps working when minimized, so it doesn't need screen space. (NDI doesn't need a bridge: Resolume has a built-in NDI output.)

---

*Original README below.*

[![Latest release](https://img.shields.io/github/v/release/maybites/TextureSharing?label=release&sort=semver)](https://github.com/maybites/TextureSharing/releases/latest)

Blender addon that allows to share textures via [Spout](http://spout.zeal.co/), [Syphon](https://syphon.github.io/), [NDI](https://ndi.video) or [OMT](https://www.openmediatransport.org) from and to blender.

This works for current Windows (Spout, NDI & OMT), Linux (NDI & OMT) and OSX (Syphon, NDI & OMT).

## State of Development

### OSX

- ✅ OSX Syphon Metal Server
- ✅ OSX Syphon OpenGL Server
- ✅ OSX Syphon Server Discovery
- ⚠️ OSX Syphon Metal Client (blender 4.x upwards) 
- ❌ OSX Syphon OpenGL Client (Intel Macs)

### Windows

- ✅ Windows Spout Sender
- ✅ Windows Spout Sender Discovery 
- ⚠️ Windows Spout Receiver 

### Linux, Windows, OSX

- ✅ NDI Sender
- ✅ NDI Sender Discovery
- ⚠️ NDI Receiver

- ✅ OMT Sender
- ✅ OMT Sender Discovery
- ⚠️ OMT Receiver

---

✅ = Works | ⚠️ = Performance issues. See below. | ❌ = not implemented.

## Installation

Please make sure you have the most current Blender installed.

1. Download the latest release zip from the [**Releases** page](https://github.com/maybites/TextureSharing/releases/latest) (`TextureSharing-vX.Y.Z.zip`).
   (Alternatively, the bleeding-edge [master as a zip](https://github.com/maybites/TextureSharing/archive/refs/heads/master.zip) — note this is unpackaged source, not a release build.)

2. In Blender > Menu > Preferences > Add-ons > install the downloaded zip via *Install from Disk*, then search for and enable the 'TextureSharing' add-on.

3. Press the buttons to install the NDI (cyndilib) and OMT (cyomtlib) libraries. On Linux, OMT needs Avahi for discovery, see [OMT on Linux](#omt-on-linux).

4. If available, press the button to install the SpoutGL or syphon-python library via pip.

5. Once the library is installed, disable and reenable the addon.

6. If the addon doesn't show a successfully loaded python-library, then try restarting blender.

7. Save and close preferences.

## Usage

See the current limitation above under **State of Development**

### Sharing Textures

For sharing you need a **Camera** object.

The plugin adds a panel to the **Camera** properties called 'Share texture'. The following properties are available:

![Panel](./documentation/panel.png)

* The streaming type (NDI, Spout, Syphon or OMT)
* The sender (also known as server) name is default set to the camera name.
* use color management (recommended).
* render transparent background. (⚠️ seems to work only for 'Display in solid mode')
* vertical flip of the output texture.
* show preview inside viewport.
* steady stream (NDI and OMT only): keep resending the last frame at the scene frame rate while the viewport is idle. Otherwise a frame is only sent when the viewport redraws.
* capture/streaming resolution.
* chose a workspace with the desired render / shading preferences.
* chose a scene and layer setup to render.

You should be able to create as many **Cameras** and share textures as you wish.

### Receiving Shared Textures

The plugin adds a panel to the UV-Editor Tools 'Share texture'.

![Panel](./documentation/receivePanel.png)

* create a new image and name it accordingly (in the above case 'Spout')
* press update to get all available shared textures.
* select a sender/server
* press 'create'
* select the image inside the pane.
* enable the receiver

The receiver will automatically adjust the image size to the size of the received texture. 

## Issues

### Receiver

With the current implementation the update speed is very low (a few frames a second). 
Thats because the received texture needs to be copied into an image buffer on the CPU.

-> https://docs.blender.org/api/current/bpy.types.Image.html#bpy.types.Image.pixels

If anybody knows a more efficient way to do this, please let me know.

### OMT on Linux

OMT finds senders through Avahi. Install `libavahi-client3` (Debian/Ubuntu) or `avahi-libs` (Fedora/RHEL) and make sure `avahi-daemon` is running.

Without Avahi, Blender can still send over OMT, but no sources are discovered: the receiver list in Blender stays empty, and other applications have to connect to Blender's sender by its `omt://host:port` address.

### deinstallation

When desinstalling a package, blender needs to be restarted to reflect the missing package in the userinterface.

## Releasing a new version

Releases are built automatically by GitHub Actions when a version tag is pushed. To cut a release:

1. Bump `bl_info["version"]` in `__init__.py`, e.g. `"version": (9, 1, 0)`.
2. Commit the change:

   ```bash
   git commit -am "Release v9.1.0"
   ```

3. Tag with a matching `vMAJOR.MINOR.PATCH` tag and push:

   ```bash
   git tag v9.1.0
   git push origin master --tags
   ```

The workflow verifies the tag matches `bl_info["version"]` (and fails otherwise), packages the addon as `TextureSharing-vX.Y.Z.zip`, and publishes it on the [Releases page](https://github.com/maybites/TextureSharing/releases) with auto-generated release notes.

## Credits

Blender Plugin by Martin Froehlich.

### Special Thanks:

* Lyn Jarvis for developing [Spout](http://spout.zeal.co/)
* Tom Butterworth and Anton Marini for developing [Syphon](https://syphon.github.io/)
* Jason for the python wrappper [SpoutGL for Python](https://github.com/jlai/Python-SpoutGL) 
* Florian Bruggisser for the python wrappper [syphon-python](https://github.com/cansik/syphon-python)
* The [Open Media Transport](https://www.openmediatransport.org) project and the [cyomtlib](https://pypi.org/project/cyomtlib/) python wrapper for OMT
* Without the valuable [hint](https://docs.blender.org/api/master/gpu.html#rendering-the-3d-view-into-a-texture) from Jonas Dichelle I would still dab in darkness...
* [CAD_Sketcher](https://github.com/hlorus/CAD_Sketcher) showed me how to dynamically install the needed libraries. Hurray to Opensource!

### Very Special Thanks

* Python support by Florian Bruggisser - without him, the flawless working of spyhon in blender would still be a dream.
* Spout Directory/Receiver implemented by Jonathan Chemla 
