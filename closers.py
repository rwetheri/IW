"""Remove closing offers of help ("Let me know if you need anything else.") from replies.

The prompt already tells the model not to end this way, but models still do now and
then. A listener walking through a building hears every word, so these are trimmed
from the end of a reply. Only the reply's last sentences are checked, and only
general offers are removed: a specific question the user needs to answer ("Is the
door on your left open?") is kept.
"""
import re

_CLOSER = re.compile(
    r"(?:"
    r"let me know\b|feel free to\b|don'?t hesitate to\b|i'?m (?:here|happy|glad) to help\b|"
    r"i'?m here (?:if|whenever|for)\b|hope (?:this|that) helps\b|happy to help\b|"
    r"is there anything else\b|anything else (?:i can|you'?d like|you need)\b|"
    r"(?:just )?ask (?:me )?if you (?:need|want|have)\b|if you (?:need|want|have) (?:any(?:thing)?|more|further|other)\b|"
    r"would you like (?:me to (?:help|guide|assist|describe more|keep|continue)|more|further|any(?:thing)? (?:more|else)|additional|help)\b|"
    r"do you (?:need|want) (?:more|further|any(?:thing)? (?:more|else)|additional|help)\b|"
    r"can i help (?:you )?with anything\b|good luck\b|stay safe\b"
    r")",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"[^.!?]+[.!?]*\s*")


def trim_closers(text):
    """Drop general offers of help from the end of a reply, never the whole reply."""
    sentences = _SENTENCE.findall((text or "").strip())
    while len(sentences) > 1 and _CLOSER.match(sentences[-1].strip()):
        sentences.pop()
    return "".join(sentences).strip()
