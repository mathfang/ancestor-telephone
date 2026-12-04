"""Telephone audio: G.711 mu-law and the sample-rate changes between the phone (8 kHz) and the Mac (48 kHz).

Pure numpy, no state except the small filter tails the resamplers carry between blocks.
"""
import numpy as np

PHONE_RATE = 8000
FRAME = 160  # 20 ms at 8 kHz: what Twilio sends and expects

_BIAS, _CLIP = 0x84, 32635


def mulaw_decode(data: bytes) -> np.ndarray:
    """mu-law bytes -> int16 samples."""
    u = ~np.frombuffer(data, dtype=np.uint8)
    sign = u & 0x80
    exponent = (u >> 4) & 0x07
    mantissa = u & 0x0F
    magnitude = ((mantissa.astype(np.int32) << 3) + _BIAS) << exponent
    return np.where(sign, _BIAS - magnitude, magnitude - _BIAS).astype(np.int16)


def mulaw_encode(pcm: np.ndarray) -> bytes:
    """int16 samples -> mu-law bytes."""
    x = pcm.astype(np.int32)
    sign = np.where(x < 0, 0x80, 0)
    x = np.minimum(np.abs(x), _CLIP) + _BIAS
    exponent = np.floor(np.log2(x)).astype(np.int32) - 7
    exponent = np.clip(exponent, 0, 7)
    mantissa = (x >> (exponent + 3)) & 0x0F
    return (~(sign | (exponent << 4) | mantissa) & 0xFF).astype(np.uint8).tobytes()


def _lowpass(cutoff: float, rate: float, taps: int = 95) -> np.ndarray:
    """Windowed-sinc low-pass FIR, unity gain at DC."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff / rate * n) * np.hamming(taps)
    return h / h.sum()


class Downsampler:
    """Mac audio (float, e.g. 48 kHz) -> phone int16 at 8 kHz, block by block without seams."""

    def __init__(self, rate_in: int, rate_out: int = PHONE_RATE):
        if rate_in % rate_out:
            raise ValueError(f'{rate_in} Hz is not a multiple of {rate_out} Hz')
        self.step = rate_in // rate_out
        self.h = _lowpass(0.45 * rate_out, rate_in)
        self.tail = np.zeros(len(self.h) - 1)
        self.phase = 0

    def __call__(self, block: np.ndarray) -> np.ndarray:
        x = np.concatenate([self.tail, block.astype(np.float64)])
        y = np.convolve(x, self.h, mode='valid')
        self.tail = x[-(len(self.h) - 1):]
        out = y[self.phase::self.step]
        self.phase = (self.phase - len(y)) % self.step
        return np.clip(out * 32767, -32768, 32767).astype(np.int16)


def upsample2(pcm: np.ndarray) -> np.ndarray:
    """8 kHz -> 16 kHz for the recogniser (linear interpolation is plenty for speech recognition)."""
    x = pcm.astype(np.float32)
    mid = (x + np.append(x[1:], x[-1])) / 2
    return np.stack([x, mid], axis=1).reshape(-1).astype(np.int16)
