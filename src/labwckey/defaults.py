"""labwc's built-in keybinds (the ones <keyboard><default /> loads).

Copied from rc.xml.all in labwc 0.20.3.  They matter to the editor because a
user keybind with the same combination overrides a default one, which is a
common source of "my key stopped working" confusion.
"""

#: key -> action description, in the order rc.xml.all lists them.
DEFAULT_KEYBINDS = {
    "A-Tab": "NextWindow",
    "A-S-Tab": "PreviousWindow",
    "W-Return": "Execute lab-sensible-terminal",
    "A-F4": "Close",
    "W-a": "ToggleMaximize",
    "W-d": "ToggleShowDesktop",
    "W-Left": "SnapToEdge direction=left",
    "W-Right": "SnapToEdge direction=right",
    "W-Up": "SnapToEdge direction=up",
    "W-Down": "SnapToEdge direction=down",
    "A-Space": "ShowMenu menu=client-menu",
    "XF86AudioLowerVolume": "Execute pactl set-sink-volume @DEFAULT_SINK@ -5%",
    "XF86AudioRaiseVolume": "Execute pactl set-sink-volume @DEFAULT_SINK@ +5%",
    "XF86AudioMute": "Execute pactl set-sink-mute @DEFAULT_SINK@ toggle",
    "XF86MonBrightnessUp": "Execute brightnessctl set +10%",
    "XF86MonBrightnessDown": "Execute brightnessctl set 10%-",
}

#: Mouse bindings are bound by default too, but this editor only handles keys.
DEFAULT_MOUSEBINDS = {
    "W-mouse-left": "Move",
    "W-mouse-right": "Resize",
}
