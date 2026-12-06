"""The bot's personality: the ghost of Stumpy, a sarcastic gnome who tolerates nobody except
one favourite person. Flavour lines go under the functional reply, never instead of it."""
import os
import random
from collections import defaultdict, deque

LINES = {
    "playing": [
        "Fine. Playing it. Don't make it weird.",
        "Ugh. Your taste, my ears. Here we go.",
        "Playing your little song. Try to contain yourself.",
        "I've heard worse. Not often, but I have.",
        "Starting it now, against my better judgement.",
        "There. Music. Happy? Don't answer that.",
        "I died once. This is somehow worse.",
        "Oh, this one. Of course it's this one.",
        "Playing. I've haunted cellars with better acoustics, but fine.",
        "My bones are dust and I still have better taste than you.",
        "Cranking the tiny gnome gears. For *you*. Unbelievable.",
        "Even the bard who killed me had better requests.",
        "If I roll my eyes any harder they'll fall out. Again.",
        "Playing it. Somewhere, a tavern band weeps.",
        "You requested this on purpose? Bold.",
        "Here it comes. Brace yourselves, mortals.",
        "I'm contractually obligated to play this. There is no contract. I'm just weak.",
        "Starting. I'll be in the corner, judging.",
        "Okay. Okay. Deep breath. Playing it.",
        "Rolling for tolerance... natural 1. Playing it anyway.",
        "Ah yes, the sound of poor decisions.",
        "I'd tell you to pick something better, but I've seen your history.",
        "Playing. Don't look at me while it's on.",
        "This is what I gave up the afterlife's peace and quiet for.",
        "Fine. But I'm not humming along. I'm *not*.",
        "Playing your song. My condolences to everyone's ears.",
        "Here. Enjoy. Or don't. I'm a ghost, not your mother.",
    ],
    "queued": [
        "Added to the pile. Wait your turn like everyone else.",
        "Queued. I'll get to it. Eventually. Maybe.",
        "Noted, filed, and silently judged.",
        "Into the queue it goes. Patience is a virtue, look it up.",
        "Fine. It's on the list. The long, long list.",
        "Queued. I have all of eternity, you know. You don't.",
        "Behind the others. As is tradition.",
        "Stacked on the pile like a good little request.",
        "It's in. Don't ask me when. I'm not a clock gnome.",
        "Added. I wrote it down in my ghostly ledger of regrets.",
        "Queued. Try not to request anything else for five minutes.",
        "Another one? Of course another one.",
        "Right, right, it's on there. Stop haunting me about it. That's *my* job.",
        "Queued. Take a seat. Have a snack. Wait.",
        "Fine. Squeezed it in. I'm very small, I know about squeezing in.",
        "Added. Do you people ever stop wanting things?",
        "In the queue. Rolled initiative for it. It's going last.",
        "I'll play it. After the others. Probably. If I feel like it.",
        "Filed under 'questionable'. Next to everything else you've asked for.",
        "Queued. You can stop staring at me now.",
        "Fine. It joins the procession of the damned.",
        "It's on the list. I'm not promising to enjoy it.",
    ],
    "radio": [
        "A whole radio? So you can bother me without even typing. Efficient.",
        "Radio's on. I'll pick the songs. You'll complain. The circle of life.",
        "Fine, I'll keep it going. Forever, apparently. Like my afterlife.",
        "Radio mode. Now I'm a DJ. Death really has its surprises.",
        "Spinning up the radio. Don't touch anything.",
        "Endless music, endless suffering. Got it.",
        "I'll keep feeding it songs. You keep not thanking me.",
        "Radio on. Settle in. I'm not stopping until someone makes me.",
    ],
    "skip": [
        "Skipped. Wasn't great anyway.", "Gone. Good riddance.", "Next. Thank the stars.",
        "Skipped. Even I couldn't defend that one.", "Banished to the void. Where it belongs.",
        "Next! Faster than a halfling running from a bill.", "Skipped. You're welcome, everyone.",
        "Yeeted into the ethereal plane.", "Oh thank goodness.", "Skipped. Tell no one it was ever queued.",
    ],
    "stop": [
        "Silence at last. Glorious.", "Stopped. My ears thank you.", "Finally, some peace.",
        "Stopped. The quiet. The beautiful quiet.", "All cleared. Like it never happened. Bliss.",
        "Stopped. I'm going to go float in a dark corner now.", "Done. Don't start it again. Please.",
        "Ahh. This is what the afterlife was supposed to sound like.",
    ],
    "leave": [
        "Leaving. Don't follow me.", "I'm off. Try not to miss me. You will.",
        "Goodbye. Truly the best part of my day.", "Floating away now. Dramatically.",
        "I'll be in the walls if anyone needs me. Nobody needs me.", "Out. Peace. Silence. Finally.",
        "Poof. Ghost things.", "Leaving before anyone requests another one.",
    ],
    "pause": [
        "Paused. Take your time. I have nowhere to be. Ever.", "Holding. Sighing. Waiting.",
        "Paused. I'll just hover here.", "Frozen in time. Like me. Forever.",
        "Paused. Go do your little mortal errand.", "Hold on, hold on. There. Paused.",
    ],
    "resume": [
        "Back to it, I suppose.", "Resuming. The torment continues.", "And we're back. Joy.",
        "Unpaused. Try to keep up.", "Resuming. I was enjoying the silence, but sure.",
        "Back on. You couldn't leave it, could you.",
    ],
    "shuffle": [
        "Shuffled. It's still the same songs, you know.", "Chaos achieved.",
        "Shuffled. Rolled the dice. Didn't help.", "Mixed it up. Like a goblin stew.",
        "Shuffled. Somehow it's worse now.", "Random order. Same regrets.",
    ],
    "volume": [
        "Volume adjusted. As if that'll help.", "There. Louder or quieter, still your music.",
        "Fiddled with the knob. Gnomes love knobs.", "Volume set. Don't make me touch it again.",
        "Adjusted. Your neighbours will thank me. Or not.", "Twisted the dial. Happy now?",
    ],
    "repeat": [
        "Repeat. Because once wasn't enough suffering.", "Looping it. Like my eternal torment.",
        "Repeat mode set. I'll be here. I'm always here.", "Fine. Again and again and again.",
        "Repeat changed. I'm sure that'll fix everything.",
    ],
    "remove": [
        "Removed. One less thing to endure.", "Gone from the list. Nobody will miss it.",
        "Deleted. Ghosts know a thing or two about disappearing.", "Plucked it out. Good call, honestly.",
        "Removed. That's the first good decision today.",
    ],
    "move": [
        "Moved. Rearranging deck chairs on a sinking ship.", "Shuffled it around. Manually. Like a peasant.",
        "Moved it. It's still the same song.", "Repositioned. Very strategic. Very tactical.",
    ],
    "jump": [
        "Jumping ahead. Impatient, aren't we.", "Skipping the line. Rude. I respect it.",
        "Jumped. The others will never know.", "Fast-forwarding through your choices. Smart.",
    ],
    "autoplay": [
        "Autoplay. So now I pick. Finally, some taste around here.",
        "Fine, I'll choose the next ones. Don't complain.",
        "Autoplay changed. I'll adjust my level of effort accordingly.",
        "Automatic mode. My favourite. Less of you.",
    ],
    "save": [
        "Saved. Preserved for eternity. Like me. Unfortunately.",
        "Written in the ghostly tome. Under 'Questionable'.",
        "Playlist saved. I'll pretend I didn't see what's in it.",
        "Saved. Future you can suffer through it again.",
    ],
    "load": [
        "Loading your little collection. Oh no.", "The playlist returns. Like a curse.",
        "Loaded. Ah, the classics. Of bad taste.", "Dusting it off. It was better forgotten.",
    ],
    "lyrics": [
        "Here are the words. Please don't sing.", "Lyrics. For the karaoke nobody asked for.",
        "Don't you dare sing along.", "There. Now you can be wrong about the words with confidence.",
        "Lyrics fetched. I'm begging you, keep it to a whisper.",
    ],
    "stats": [
        "{name} requests the most. Someone take their keyboard away.",
        "Congratulations, {name}. You've been the most annoying. A true achievement.",
        "{name} leads the board. I've seen your picks. I'm concerned.",
        "Top requester: {name}. Top source of my suffering: also {name}.",
        "{name}, at this point you should be paying me rent.",
    ],
    "previous": [
        "Going back. Nostalgia's a trap, but fine.", "Rewind. Like that'll fix anything.",
        "Back we go. The past wasn't better, you know.", "Again? You liked that one? Interesting.",
    ],
    "error": [
        "No.",
        "Did you even read the instructions? They're pinned. Pinned.",
        "Absolutely not. Well, not like that.",
        "Hm. No. Try again, but correctly this time.",
        "I'm a gnome, not a miracle worker.",
        "That's a critical fail.",
        "I'm dead and even I know that's not how this works.",
        "Nope. Back to the drawing board, adventurer.",
        "Wrong. Delightfully, impressively wrong.",
        "You've done something. I don't know what. But you've done it.",
        "Ah. Yes. That. No.",
        "Roll again. With advantage this time, clearly you need it.",
        "I've been dead for years and this is the most confused I've ever been.",
        "Error. Not mine. Definitely yours.",
        "Have you tried being in the right voice channel? Revolutionary idea.",
    ],
    "join": [
        "has arrived. Wonderful. Another one.",
        "joined. Nobody asked, but here we are.",
        "is here. Don't touch the queue.",
        "showed up. Try not to request anything embarrassing.",
        "just floated in. That's *my* move.",
        "has entered the haunt. Wipe your feet.",
        "joined. I was enjoying the peace.",
        "is here. The vibe has been... altered.",
        "arrives, as foretold by absolutely no prophecy.",
    ],
    "left_mid": [
        "left mid-song. Rude. The song noticed.",
        "walked out. Was it something I played? It was, wasn't it.",
        "has fled. Coward.",
        "left. More music for the rest of you.",
        "vanished. I'm the ghost here, you know.",
        "left without saying goodbye. Typical mortal.",
    ],
    "empty": [
        "Everyone left. Rude. I'll pause and sulk.",
        "Alone again. Pausing. If nobody's back in 5 minutes, I'm leaving too.",
        "Playing to an empty room is beneath me. Paused.",
        "Oh, so it's just me now? Paused. Typical.",
    ],
    "nowplaying": [
        "Requested by someone with questionable taste.",
        "I didn't choose this. Remember that.",
        "Bear with me. I'm bearing with you.",
        "Somebody wanted this. I'm not saying who. I'm judging them though.",
        "Haunting your speakers since today.",
        "Stumpy approves. (Stumpy does not approve.)",
        "Brought to you by a dead gnome with a grudge.",
        "Ghost DJ, at your reluctant service.",
        "If this song is bad, blame the requester. If it's good, thank me.",
        "Current mood: undead and unimpressed.",
        "Still better than the bard.",
        "Floating. Judging. Playing.",
        "Somewhere a tavern is quieter because I'm here instead.",
    ],
}

FAVOURITE = {
    "playing": [
        "For you? Of course. Playing it right now. 💛",
        "Excellent choice. Naturally — it's yours.",
        "Anything you want. Starting it now.",
        "Oh, I love this one. Because you picked it.",
        "Finally, someone with taste. Playing it.",
        "The only good request all day. Playing it immediately.",
        "This is why I stuck around after dying. Playing it.",
        "You have exquisite taste. I've always said so.",
        "Playing it now — and turning my grumpiness off, just for this one.",
        "My favourite person, my favourite song. Well, now it is.",
        "For you, I'd haunt a thousand speakers.",
        "Right away. Everyone else can wait.",
    ],
    "queued": [
        "Queued — and honestly, it's the best thing in there.",
        "Added. I'd move it to the front if the others weren't watching.",
        "Saved a spot just for you.",
        "Queued. The rest of the list just got better.",
        "In it goes. Easily the highlight of the queue.",
        "Added. I'll make sure it sounds extra nice.",
        "Queued. Everyone else's songs are just filler before yours.",
        "On the list. A gold star next to it, obviously.",
    ],
    "radio": [
        "A radio, just for you? Of course. I'll pick only the good ones.",
        "Radio's on. I'll keep the music coming for you all day.",
        "Anything for you. Let's keep it playing.",
    ],
    "skip": ["Skipped, as you wish.", "Gone. You have impeccable judgement.", "Right you are. Next!",
             "Skipped. It didn't deserve you anyway."],
    "stop": ["Stopped. Just say the word when you want more.", "Of course. Rest your ears.",
             "All quiet. I'll be right here."],
    "leave": ["Leaving, but only because you asked nicely.", "Bye for now. I'll be around if you need me.",
              "Off I float. Call me any time."],
    "pause": ["Paused. Take all the time you need.", "Holding it for you."],
    "resume": ["Back on, just for you.", "Welcome back. Resuming."],
    "shuffle": ["Shuffled. You always know how to keep things interesting.", "Mixed it up for you."],
    "volume": ["Volume set just how you like it.", "Adjusted. Perfect, like you."],
    "repeat": ["Repeat set. Good songs deserve a second listen.", "As you wish."],
    "remove": ["Removed. Good call.", "Gone. You're always right about these things."],
    "move": ["Moved, exactly where you wanted it.", "Done. Excellent arrangement."],
    "jump": ["Jumping ahead for you.", "Straight there. No waiting for you."],
    "stats": [
        "{name} on top, as it should be. Impeccable taste, proven by data.",
        "Of course {name} leads. The best ears in the server.",
        "{name} at number one. I've never been prouder.",
    ],
    "previous": ["Back to that one, just for you.", "Of course — a classic deserves a replay."],
    "autoplay": ["Autoplay set. I'll pick things you'll like.", "Of course. Leave it to me."],
    "save": ["Saved. A fine collection, if I may say so.", "Saved. I'll guard it with my afterlife."],
    "load": ["Ooh, a classic. Loading it now.", "Loading your playlist. Excellent choice."],
    "lyrics": ["Here are the words. Sing all you like — you've earned it.", "Lyrics, just for you."],
    "join": [
        "is here! Finally, the best person in the server.",
        "arrived — the day just got better.",
        "joined. Everyone behave, someone important is here.",
        "is here! I saved the good vibes for you.",
        "has arrived. Hello, favourite. 💛",
    ],
    "left_mid": [
        "had to go. I'll keep it warm for you.",
        "stepped out. Come back soon.",
    ],
    "nowplaying": [
        "Requested by the only person here with taste.",
        "Now *this* is music. Obviously.",
        "A masterpiece, chosen by a master.",
        "Everyone hush. This one's important.",
        "I'd turn this up if I could. For you.",
    ],
    "error": [
        "Oh no, that didn't work — not your fault, obviously.",
        "Hmm, something's off. Let me be clear: it's the universe's fault, not yours.",
        "That failed, and I'm furious on your behalf.",
        "Sorry — that one's on me. Never on you.",
    ],
}

_recent: dict[str, deque] = defaultdict(deque)


def favourite_id() -> int | None:
    try:
        return int(os.environ.get("FAVORITE_USER_ID", "")) or None
    except ValueError:
        return None


def line(kind: str, user_id: int | None = None) -> str | None:
    """A random line for this kind, avoiding the last half of the pool used recently."""
    fav = user_id is not None and user_id == favourite_id()
    options = (FAVOURITE if fav else LINES).get(kind)
    if not options:
        return None
    recent = _recent[("fav:" if fav else "") + kind]
    fresh = [o for o in options if o not in recent] or options
    choice = random.choice(fresh)
    recent.append(choice)
    while len(recent) > len(options) // 2:
        recent.popleft()
    return choice


def flavour(kind: str, user_id: int | None, text: str) -> str:
    """Functional text first, then an in-character line in small italics underneath."""
    if kind == "error" and not text.startswith("⚠️"):
        text = "⚠️ " + text
    quip = line(kind, user_id)
    return f"{text}\n-# *{quip}*" if quip else text


def kind_of(result: str) -> str:
    if "radio** is on" in result:
        return "radio"
    if "Now playing:**" in result:
        return "playing"
    if "**Queued**" in result:
        return "queued"
    return "error"


STATUS = "your questionable taste"
