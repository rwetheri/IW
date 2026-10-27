"""Direction tags: the model ends each reply with a DIRECTION line, which becomes a vibration.

The line is removed before the reply is shown or spoken, so the user only feels it.
Anything missing or unrecognized becomes "none", so a bad tag can never produce a
wrong direction buzz; the phone just plays the ordinary "listen" pattern instead.
"""
import re

DIRECTIONS = ("ahead", "left", "right", "back", "arrived", "stop", "none")

DIRECTION_RULE = (
    "After your reply, on its own final line, write DIRECTION: followed by exactly one word for "
    "the main way your reply tells or describes the user should move next: ahead (straight on), "
    "left, right (including slight turns and veering), back (turn around), arrived (they have "
    "reached their goal), stop (there is an immediate hazard and they should stop), or none (no "
    "movement, for example when answering a question or asking for another photo). Use stop "
    "whenever you warn about an immediate collision or fall hazard. This line becomes a vibration "
    "and is removed before the user hears you, so never mention it, and always also say the "
    "direction in words in the reply itself."
)

_TAG = re.compile(r"^[ \t]*DIRECTION[ \t]*:[ \t]*([A-Za-z]+)[ \t.]*$", re.IGNORECASE | re.MULTILINE)


def split_direction(text):
    """Return (reply without any DIRECTION lines, direction)."""
    text = text or ""
    found = _TAG.findall(text)
    cleaned = _TAG.sub("", text).strip()
    direction = found[-1].lower() if found else "none"
    if direction not in DIRECTIONS:
        direction = "none"
    return cleaned, direction
