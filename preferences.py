"""Newer Wayfinder settings, and settings Wayfinder can suggest from the chat.

The newer settings are optional in a request: an older browser that doesn't send
them gets the same behavior as before. Each one adds a sentence or two to the
system prompt (see preference_prompt_parts).

Suggestions: when the user says something that implies a lasting preference
("stop telling me about bags on the floor"), the model adds a hidden SETTING line
to its reply. The server removes the line, checks it against SUGGESTABLE, and
returns a suggestion with a question written here, not by the model. The app asks
the user, and nothing changes until they say yes.
"""
import re

DIRECTION_STYLES = ("leftRight", "clock")
DISTANCE_UNITS = ("feet", "steps", "meters")
MOBILITY_AIDS = (None, "cane", "guideDog", "sightedGuide", "none")
LANDMARKS = ("elevators", "stairs", "restrooms", "exits", "signs")

DEFAULT_PREFERENCES = {
    "directionStyle": "leftRight",
    "distanceUnit": "feet",
    "mobilityAid": None,
    "usableVision": False,
    "landmarks": {"elevators": True, "stairs": True, "restrooms": False, "exits": False, "signs": True},
}

LANDMARK_NAMES = {
    "elevators": "elevators",
    "stairs": "stairs and escalators",
    "restrooms": "restrooms",
    "exits": "exits",
    "signs": "signs and room numbers",
}


def validate_preferences(settings):
    """Return True if every newer setting that is present has a valid value."""
    if "directionStyle" in settings and settings["directionStyle"] not in DIRECTION_STYLES:
        return False
    if "distanceUnit" in settings and settings["distanceUnit"] not in DISTANCE_UNITS:
        return False
    if "mobilityAid" in settings and settings["mobilityAid"] not in MOBILITY_AIDS:
        return False
    if "usableVision" in settings and not isinstance(settings["usableVision"], bool):
        return False
    if "landmarks" in settings:
        landmarks = settings["landmarks"]
        if not isinstance(landmarks, dict) or any(
                key not in LANDMARKS or not isinstance(value, bool) for key, value in landmarks.items()):
            return False
    return True


def preference(settings, key):
    value = settings.get(key, DEFAULT_PREFERENCES[key])
    if key == "landmarks":
        return {**DEFAULT_PREFERENCES["landmarks"], **(value or {})}
    return value


def preference_prompt_parts(settings):
    parts = []
    if preference(settings, "directionStyle") == "clock":
        parts.append(
            "Give directions as clock positions relative to the way the user is facing, where twelve "
            "o'clock is straight ahead, three o'clock is directly right, and six o'clock is behind "
            "(\"a door at two o'clock\"). Use clock positions instead of left and right, including in "
            "the examples elsewhere in these instructions. The DIRECTION line still uses its own words."
        )
    unit = preference(settings, "distanceUnit")
    if unit == "steps":
        parts.append("Give distances in walking steps (\"about eight steps ahead\"), not feet or meters.")
    elif unit == "meters":
        parts.append("Give distances in meters (\"about three meters ahead\"), not feet or steps.")

    aid = preference(settings, "mobilityAid")
    if aid == "cane":
        parts.append(
            "The user travels with a long white cane. Their cane finds low obstacles and the floor "
            "just ahead, so focus on what a cane can't: things at waist or head height, where doors "
            "and turns are, and landmarks they can find by touch, like a wall to trail or a change "
            "in floor surface."
        )
    elif aid == "guideDog":
        parts.append(
            "The user travels with a guide dog, which steers them around obstacles. Focus on where to "
            "go: doors, turns, signs, and their destination. Don't describe small items on the floor "
            "unless they block the whole path. Still warn about stairs and drops."
        )
    elif aid == "sightedGuide":
        parts.append(
            "The user often travels with a sighted guide. They may share your description with "
            "their guide, so keep it clear and concrete."
        )
    elif aid == "none":
        parts.append(
            "The user doesn't use a cane or guide dog, so be careful to mention obstacles in their "
            "path and changes in floor level."
        )

    if preference(settings, "usableVision"):
        parts.append(
            "The user has some usable vision. Where it helps them find things, mention strong colors, "
            "high-contrast edges, and lighting (\"the bright red door\", \"a dark doorway on a white "
            "wall\"), but never rely on them alone."
        )

    landmarks = preference(settings, "landmarks")
    wanted = [LANDMARK_NAMES[key] for key in LANDMARKS if landmarks.get(key)]
    if wanted:
        parts.append("Always point out these when you can see them, even if they aren't the user's goal: "
                     + ", ".join(wanted) + ".")
    return parts


# What the model may suggest, and the question the app asks for each value.
# Keys use dots for nested settings. Values are strings in the SETTING line.
SUGGESTABLE = {
    "obstacles.physicalFeatures": {"on": True, "off": False},
    "obstacles.floorDrops": {"on": True, "off": False},
    "obstacles.floorItems": {"on": True, "off": False},
    "confidenceLanguage": {"on": True, "off": False},
    "navigationMode": {"user": "user", "device": "device"},
    "detailLevel": {"less": "less", "more": "more"},
    "directionStyle": {"clock": "clock", "leftRight": "leftRight"},
    "distanceUnit": {"feet": "feet", "steps": "steps", "meters": "meters"},
    "usableVision": {"on": True, "off": False},
    **{f"landmarks.{key}": {"on": True, "off": False} for key in LANDMARKS},
}

_OBSTACLE_NAMES = {
    "physicalFeatures": "walls, doorways, and open space",
    "floorDrops": "steps, curbs, and other changes in floor level",
    "floorItems": "items on the floor, like bags and furniture",
}


def suggestion_question(key, value):
    """The yes-or-no question the app asks. Written here, never by the model."""
    group, _, name = key.partition(".")
    if group == "obstacles":
        return f"{'Describe' if value else 'Stop describing'} {_OBSTACLE_NAMES[name]}?"
    if group == "landmarks":
        return f"{'Always point out' if value else 'Stop always pointing out'} {LANDMARK_NAMES[name]}?"
    if key == "confidenceLanguage":
        return "Say when Wayfinder isn't sure?" if value else "Stop saying when Wayfinder isn't sure?"
    if key == "navigationMode":
        return ("Switch to describing the space and letting you decide how to move?" if value == "user"
                else "Switch to telling you what to do, step by step?")
    if key == "detailLevel":
        return f"Use {'less' if value < 3 else 'more' if value > 3 else 'medium'} detail (level {value} of 5)?"
    if key == "directionStyle":
        return ("Give directions as clock positions, like a door at 2 o'clock?" if value == "clock"
                else "Give directions as left and right?")
    if key == "distanceUnit":
        return f"Give distances in {value}?"
    if key == "usableVision":
        return ("Mention colors, contrast, and lighting, for your usable vision?" if value
                else "Stop mentioning colors, contrast, and lighting?")
    raise KeyError(key)


SUGGESTION_RULE = (
    "Settings from the chat. If the user's latest message clearly states a lasting preference about "
    "how you should talk to them, not a one-time request, answer as usual and then, on its own line "
    "just before the DIRECTION line, write SETTING: followed by exactly one of: "
    + "; ".join(f"{key}={'|'.join(values)}" for key, values in SUGGESTABLE.items())
    + ". For example, \"stop telling me about chairs and bags\" is obstacles.floorItems=off, \"that's "
    "too much, keep it short\" is detailLevel=less, and \"use clock positions\" is directionStyle=clock. "
    "The app will ask the user before changing anything, so don't say you changed a setting; you may "
    "say you can update their settings if they'd like. Write at most one SETTING line, and none if "
    "the preference matches their current settings, is unclear, or the user is dealing with a hazard. "
    "This line is removed before the user hears you."
)

_SETTING_LINE = re.compile(r"^[ \t]*SETTING[ \t]*:[ \t]*([A-Za-z.]+)[ \t]*=[ \t]*([A-Za-z0-9]+)[ \t.]*(?:\n|$)",
                           re.IGNORECASE | re.MULTILINE)


def _current(settings, key):
    group, _, name = key.partition(".")
    if group == "obstacles":
        return (settings.get("obstacles") or {}).get(name)
    if group == "landmarks":
        return preference(settings, "landmarks").get(name)
    if key in DEFAULT_PREFERENCES:
        return preference(settings, key)
    return settings.get(key)


def split_setting(text, settings):
    """Return (reply without SETTING lines, suggestion or None).

    A suggestion is {"key", "value", "question"}. Unknown keys or values, and
    changes that wouldn't change anything, are dropped, so the model can never
    ask about something the app can't do.
    """
    text = text or ""
    found = _SETTING_LINE.findall(text)
    cleaned = _SETTING_LINE.sub("", text).strip()
    if not found:
        return cleaned, None
    raw_key, raw_value = found[-1]
    key = next((k for k in SUGGESTABLE if k.lower() == raw_key.lower()), None)
    if not key:
        return cleaned, None
    value = next((v for name, v in SUGGESTABLE[key].items() if name.lower() == raw_value.lower()), None)
    if value is None:
        return cleaned, None
    if key == "detailLevel":
        current = settings.get("detailLevel", 3)
        value = max(1, current - 1) if value == "less" else min(5, current + 1)
    if _current(settings, key) == value:
        return cleaned, None
    return cleaned, {"key": key, "value": value, "question": suggestion_question(key, value)}
