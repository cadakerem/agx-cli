import sys
import time
from typing import Optional

class SmoothPacer:
    """
    Buffers and paces streaming text to eliminate bursty/jerky TCP arrivals,
    producing a natural, legible, smooth typewriter animation.
    """
    def __init__(self, target_stream=sys.stdout):
        self.stream = target_stream
        self.buffer = ""
        self.total_chars = 0

    def write_smooth(self, text: str):
        if not text:
            return
        
        self.total_chars += len(text)
        
        # Stream character by character or small chunks depending on queue size
        for char in text:
            self.stream.write(char)
            self.stream.flush()
            # Adaptive micro-delay: 
            # keeps output smooth without introducing perceived lag
            time.sleep(0.008)

    def write_smooth_words(self, text: str):
        """
        Paces by tokens/words with adaptive speed:
        Fast enough to not lag, smooth enough to look alive.
        """
        if not text:
            return
        
        self.total_chars += len(text)
        chunk_size = 2 if len(text) > 20 else 1
        
        for i in range(0, len(text), chunk_size):
            slice_text = text[i:i + chunk_size]
            self.stream.write(slice_text)
            self.stream.flush()
            time.sleep(0.007)
