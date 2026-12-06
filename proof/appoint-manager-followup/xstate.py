#!/usr/bin/env python3
"""xstate.py — one-shot X window dump via python-xlib (system python3).

Usage: xstate.py <display> — prints every top-level window with
id, WM_CLASS, geometry, map state and all_event_masks (KeyPress /
KeyRelease presence is what decides whether xdotool keys can land).
Read-only.
"""
import sys

from Xlib import X, display

d = display.Display(sys.argv[1])
root = d.screen().root
for w in root.query_tree().children:
    try:
        attrs = w.get_attributes()
        geo = w.get_geometry()
        cls = w.get_wm_class()
        name = w.get_wm_name()
    except Exception as exc:  # noqa: BLE001 - window raced away
        print(f"win ? error {exc}")
        continue
    masks = attrs.all_event_masks
    kp = bool(masks & X.KeyPressMask)
    kr = bool(masks & X.KeyReleaseMask)
    print(f"win {w.id} class={cls} name={name!r} "
          f"geo={geo.width}x{geo.height}+{geo.x}+{geo.y} "
          f"map_state={attrs.map_state} "
          f"key_masks=Press:{kp} Release:{kr} all_masks={masks}")
