"""Console output of the add-on.

Errors and warnings are always printed. Informational messages are printed
unless "Quiet console" is ticked in the add-on preferences.
"""
import bpy


def verbose():
    try:
        return not bpy.context.preferences.addons[__package__].preferences.quiet_console
    except Exception:
        return True   # preferences not reachable: keep the messages


def info(*args):
    if verbose():
        print(*args)
