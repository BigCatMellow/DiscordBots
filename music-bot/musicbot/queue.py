from collections import deque
from random import shuffle
from .catalog import Track

class Playlist:
    def __init__(self, capacity: int = 100):
        self.capacity = capacity
        self.pending: deque[Track] = deque()
        self.current: Track | None = None
        self.repeat = "off"

    def enqueue(self, track: Track):
        if len(self.pending) >= self.capacity:
            raise ValueError("Queue is full")
        self.pending.append(track)

    def advance(self, completed: bool = False):
        if completed and self.current:
            if self.repeat == "track":
                return self.current
            if self.repeat == "queue" and len(self.pending) < self.capacity:
                self.pending.append(self.current)
        self.current = self.pending.popleft() if self.pending else None
        return self.current

    def shuffle(self):
        items = list(self.pending)
        shuffle(items)
        self.pending = deque(items)

    def clear(self):
        self.pending.clear()
        self.current = None
        self.repeat = "off"
