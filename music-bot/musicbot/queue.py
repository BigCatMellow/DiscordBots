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
            if self.repeat == "queue":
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

    def _index(self, position: int) -> int:
        if not 1 <= position <= len(self.pending):
            raise ValueError(f"Position must be between 1 and {len(self.pending)}." if self.pending else "The queue is empty.")
        return position - 1

    def remove(self, position: int) -> Track:
        """Remove the pending track at 1-based position."""
        i = self._index(position)
        track = self.pending[i]
        del self.pending[i]
        return track

    def move(self, source: int, target: int) -> Track:
        i, j = self._index(source), self._index(target)
        track = self.pending[i]
        del self.pending[i]
        self.pending.insert(j, track)
        return track

    def drop_before(self, position: int) -> Track:
        """Discard pending tracks ahead of position, so it plays next."""
        i = self._index(position)
        for _ in range(i):
            self.pending.popleft()
        return self.pending[0]
