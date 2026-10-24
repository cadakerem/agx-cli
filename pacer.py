import sys
import time
from typing import Optional

# Ensure UTF-8 on Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

class SmoothPacer:
    """
    Buffers and paces streaming text to eliminate bursty/jerky arrivals,
    producing a natural, smooth typewriter flow without noticeable latency.
    """
    def __init__(self, target_stream=sys.stdout):
        self.stream = target_stream
        self.total_chars = 0

    def write_smooth(self, text: str):
        if not text:
            return
        
        self.total_chars += len(text)
        
        # Adaptive chunking: if chunk is long, take slightly larger bites so we never lag behind
        chunk_size = max(1, len(text) // 4) if len(text) > 12 else 1
        delay = 0.003 if len(text) > 12 else 0.006
        
        for i in range(0, len(text), chunk_size):
            slice_text = text[i:i + chunk_size]
            self.stream.write(slice_text)
            self.stream.flush()
            time.sleep(delay)
