"""A ring of camera frames in shared memory: one writer, any number of readers, no copies.

The capture side writes each frame once, in place. Every reader (GPU network, NPU network, a recorder
in another process) gets a numpy view of the same bytes. On the UNO box the same idea applies with the
camera's DMA-BUF buffers in place of this shared memory, so the GPU can import a frame without the
processor ever touching the pixels.
"""
from multiprocessing import shared_memory

import numpy as np


class FrameRing:
    def __init__(self, shape, dtype=np.float32, slots=8, name=None):
        if slots < 1 or any(n < 1 for n in shape):
            raise ValueError("a ring needs at least one slot and a non-empty frame shape")
        self.shape, self.dtype, self.slots = tuple(shape), np.dtype(dtype), slots
        size = int(np.prod(self.shape)) * self.dtype.itemsize
        self.shm = shared_memory.SharedMemory(name=name, create=name is None, size=size * slots if name is None else 0)
        self.frames = np.ndarray((slots,) + self.shape, self.dtype, buffer=self.shm.buf)
        self.name, self.count = self.shm.name, 0

    def slot(self):
        """The view the next frame is written into; call publish() when it is complete."""
        return self.frames[self.count % self.slots]

    def publish(self):
        self.count += 1
        return self.count - 1

    def view(self, index):
        """Frame `index` as a view, without copying. Valid until `slots` newer frames are published."""
        if self.frames is None:
            raise ValueError("the ring is closed")
        if index < 0 or (self.count and index < self.count - self.slots):
            raise IndexError(f"frame {index} is no longer in the ring")
        return self.frames[index % self.slots]

    def close(self, unlink=False):
        """Release the memory; safe to call twice."""
        if self.frames is None:
            return
        self.frames = None
        self.shm.close()
        if unlink:
            self.shm.unlink()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close(unlink=True)
