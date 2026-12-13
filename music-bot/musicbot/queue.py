from collections import Counter, deque
from random import shuffle
from .catalog import Track

class Playlist:
    def __init__(self, capacity: int = 100):
        self.capacity = capacity
        self.pending: deque[Track] = deque()
        self.current: Track | None = None
        self.repeat = "off"
        self.revision = 0

    def touch(self):
        self.revision += 1

    def enqueue(self, track: Track):
        if len(self.pending) >= self.capacity:
            raise ValueError("Queue is full")
        self.pending.append(track)
        self.touch()

    def enqueue_fair(self, track: Track) -> int:
        """Insert so requesters take turns (round-robin). Radio/autoplay tracks (no requester)
        are filler: they always stay behind real requests. Returns the 1-based position."""
        if len(self.pending) >= self.capacity:
            raise ValueError("Queue is full")
        if track.requester_id is not None:
            rounds_used = sum(1 for t in self.pending if t.requester_id == track.requester_id)
            seen: Counter = Counter()
            for i, queued in enumerate(self.pending):
                if queued.requester_id is None or seen[queued.requester_id] > rounds_used:
                    self.pending.insert(i, track)
                    self.touch()
                    return i + 1
                seen[queued.requester_id] += 1
        self.pending.append(track)
        self.touch()
        return len(self.pending)

    def advance(self, completed: bool = False):
        self.touch()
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
        self.touch()

    def clear(self):
        self.pending.clear()
        self.current = None
        self.repeat = "off"
        self.touch()

    def _index(self, position: int) -> int:
        if not 1 <= position <= len(self.pending):
            raise ValueError(f"Position must be between 1 and {len(self.pending)}." if self.pending else "The queue is empty.")
        return position - 1

    def remove(self, position: int) -> Track:
        """Remove the pending track at 1-based position."""
        i = self._index(position)
        track = self.pending[i]
        del self.pending[i]
        self.touch()
        return track

    def move(self, source: int, target: int) -> Track:
        i, j = self._index(source), self._index(target)
        track = self.pending[i]
        del self.pending[i]
        self.pending.insert(j, track)
        self.touch()
        return track

    def drop_before(self, position: int) -> Track:
        """Discard pending tracks ahead of position, so it plays next."""
        i = self._index(position)
        for _ in range(i):
            self.pending.popleft()
        self.touch()
        return self.pending[0]
