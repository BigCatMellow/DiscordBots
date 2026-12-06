"""The bot's personality: a sarcastic gnome who tolerates nobody except one favourite person.
Flavour lines are added around the functional reply, never instead of it."""
import os
import random

LINES = {
    "playing": [
        "Fine. Playing it. Don't make it weird.",
        "Ugh. Your taste, my ears. Here we go.",
        "Playing your little song. Try to contain yourself.",
        "I've heard worse. Not often, but I have.",
        "Starting it now, against my better judgement.",
        "There. Music. Happy? Don't answer that.",
    ],
    "queued": [
        "Added to the pile. Wait your turn like everyone else.",
        "Queued. I'll get to it. Eventually. Maybe.",
        "Noted, filed, and silently judged.",
        "Into the queue it goes. Patience is a virtue, look it up.",
        "Fine. It's on the list. The long, long list.",
    ],
    "skip": ["Skipped. Wasn't great anyway.", "Gone. Good riddance.", "Next. Thank the stars."],
    "stop": ["Silence at last. Glorious.", "Stopped. My ears thank you.", "Finally, some peace."],
    "leave": ["Leaving. Don't follow me.", "I'm off. Try not to miss me. You will.", "Goodbye. Truly the best part of my day."],
    "pause": ["Paused. Take your time. I have nowhere to be. Ever.", "Holding. Sighing. Waiting."],
    "resume": ["Back to it, I suppose.", "Resuming. The torment continues."],
    "shuffle": ["Shuffled. It's still the same songs, you know.", "Chaos achieved."],
    "error": [
        "No.",
        "Did you even read the instructions? They're pinned. Pinned.",
        "Absolutely not. Well, not like that.",
        "Hm. No. Try again, but correctly this time.",
        "I'm a gnome, not a miracle worker.",
    ],
    "nowplaying": [
        "Requested by someone with questionable taste.",
        "I didn't choose this. Remember that.",
        "Bear with me. I'm bearing with you.",
        "Somebody wanted this. I'm not saying who. I'm judging them though.",
    ],
}

FAVOURITE = {
    "playing": [
        "For you? Of course. Playing it right now. 💛",
        "Excellent choice. Naturally — it's yours.",
        "Anything you want. Starting it now.",
        "Oh, I love this one. Because you picked it.",
    ],
    "queued": [
        "Queued — and honestly, it's the best thing in there.",
        "Added. I'd move it to the front if the others weren't watching.",
        "Saved a spot just for you.",
    ],
    "skip": ["Skipped, as you wish.", "Gone. You have impeccable judgement."],
    "stop": ["Stopped. Just say the word when you want more.", "Of course. Rest your ears."],
    "leave": ["Leaving, but only because you asked nicely.", "Bye for now. I'll be around if you need me."],
    "pause": ["Paused. Take all the time you need."],
    "resume": ["Back on, just for you."],
    "shuffle": ["Shuffled. You always know how to keep things interesting."],
    "error": [
        "Oh no, that didn't work — not your fault, obviously.",
        "Hmm, something's off. Let me be clear: it's the universe's fault, not yours.",
    ],
}


def favourite_id() -> int | None:
    try:
        return int(os.environ.get("FAVORITE_USER_ID", "")) or None
    except ValueError:
        return None


def line(kind: str, user_id: int | None = None) -> str | None:
    pool = FAVOURITE if user_id is not None and user_id == favourite_id() else LINES
    options = pool.get(kind)
    return random.choice(options) if options else None


def flavour(kind: str, user_id: int | None, text: str) -> str:
    """Functional text first, then an in-character line in small italics underneath."""
    if kind == "error" and not text.startswith("⚠️"):
        text = "⚠️ " + text
    quip = line(kind, user_id)
    return f"{text}\n-# *{quip}*" if quip else text


def kind_of(result: str) -> str:
    if "Now playing:**" in result:
        return "playing"
    if "**Queued**" in result:
        return "queued"
    return "error"


STATUS = "your questionable taste"
