"""WILL WE EVER MEET? — the telephone bridge.

A caller dials the Twilio number. Twilio opens a two-way audio stream to this script. The script:
  1. listens to the caller (Vosk, limited to the questions in phrases.txt; keypad digits work too),
  2. tells Sonic Pi what was asked (OSC),
  3. sends whatever Sonic Pi is playing (through the BlackHole virtual cable) back into the call,
  4. hangs up when Sonic Pi says the line is dead.

Run:  python3 bridge.py            (then a tunnel to port 5050; see README.md)
Test: python3 bridge.py --tone     (no Sonic Pi or BlackHole needed: callers hear a soft tone)
"""
import argparse
import asyncio
import base64
import faulthandler
import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
from aiohttp import web, WSMsgType
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient

from phoneaudio import FRAME, PHONE_RATE, Downsampler, mulaw_decode, mulaw_encode, upsample2

HERE = Path(__file__).parent

# What the caller hears before the line opens. Twilio reads it aloud; '' for none.
GREETING = 'Press any number on the keypad to begin. For a list of keypad codes, visit math dot place.'
log = logging.getLogger('telephone')


# ── what can be asked ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Question:
    key: str
    phrases: tuple[str, ...]
    digit: str | None


def load_questions(path: Path) -> list[Question]:
    """Parse phrases.txt: `key | phrase ; phrase | digit` per line.
    A line starting with # is a comment, so # itself can be a keypad digit."""
    questions = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = [p.strip() for p in line.split('|')]
        key, phrases = parts[0], tuple(p.strip().lower() for p in parts[1].split(';') if p.strip())
        digit = parts[2] if len(parts) > 2 and parts[2] else None
        questions.append(Question(key, phrases, digit))
    return questions


def match(text: str, questions: list[Question]) -> Question | None:
    """The question whose longest phrase appears in what was heard (word-aligned)."""
    heard = f' {text.lower().strip()} '
    best, best_len = None, 0
    for q in questions:
        for p in q.phrases:
            if f' {p} ' in heard and len(p) > best_len:
                best, best_len = q, len(p)
    return best


# ── hearing the caller ────────────────────────────────────────────────────────────────────────────

class Listener:
    """Vosk speech recognition, restricted to the words in the questions so it only hears what matters."""

    def __init__(self, model_dir: Path, questions: list[Question]):
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        self.questions = questions
        words = sorted({w for q in questions for p in q.phrases for w in p.split()})
        self.recognizer = KaldiRecognizer(Model(str(model_dir)), 16000, json.dumps(words + ['[unk]']))

    def hear(self, pcm8k: np.ndarray) -> tuple[str, Question | None] | None:
        """Feed 8 kHz audio; returns (text, question) at the end of each utterance, else None."""
        if not self.recognizer.AcceptWaveform(upsample2(pcm8k).tobytes()):
            return None
        text = json.loads(self.recognizer.Result()).get('text', '').replace('[unk]', '').strip()
        return (text, match(text, self.questions)) if text else None


# ── the music's side ──────────────────────────────────────────────────────────────────────────────

class SonicPi:
    """Cues to Sonic Pi (it listens for OSC on 4560) and the one message it sends back: /hangup."""

    def __init__(self, port_out: int = 4560, port_in: int = 5051):
        self.client = SimpleUDPClient('127.0.0.1', port_out)
        self.port_in = port_in
        self.on_hangup = lambda: None

    def cue(self, address: str, *args):
        log.info('→ sonic pi %s %s', address, ' '.join(map(str, args)))
        self.client.send_message(address, list(args))

    async def listen(self):
        dispatcher = Dispatcher()
        dispatcher.map('/hangup', lambda *_: self.on_hangup())
        server = AsyncIOOSCUDPServer(('127.0.0.1', self.port_in), dispatcher, asyncio.get_running_loop())
        await server.create_serve_endpoint()


# ── what the caller hears ─────────────────────────────────────────────────────────────────────────

class MacAudio:
    """Reads Sonic Pi's output from the BlackHole virtual device and yields 20 ms phone frames.

    Reads in its own Python thread (blocking reads) rather than in a callback from the audio driver,
    which crashes some Python builds (Anaconda's, for one).
    """

    def __init__(self, device: str = 'BlackHole', rate: int = 48000, gain_db: float = 0):
        import sounddevice as sd
        self.sd, self.device, self.rate = sd, device, rate
        self.gain = 10 ** (gain_db / 20)

    def start(self, push):
        threading.Thread(target=self._run, args=(push,), daemon=True, name='blackhole').start()

    def _run(self, push):
        down = Downsampler(self.rate)
        block = self.rate // 50   # 20 ms in, 20 ms out
        pending = np.zeros(0, dtype=np.int16)
        with self.sd.InputStream(device=self.device, samplerate=self.rate, channels=2,
                                 blocksize=block, dtype='float32') as stream:
            log.info('reading %s at %d Hz, %+.0f dB', self.device, self.rate, 20 * np.log10(self.gain))
            while True:
                data, _ = stream.read(block)
                mono = np.tanh(data.mean(axis=1) * self.gain)   # boost; tanh rounds off peaks instead of clipping
                pending = np.concatenate([pending, down(mono)])
                while len(pending) >= FRAME:
                    push(pending[:FRAME]); pending = pending[FRAME:]


class ToneAudio:
    """Stand-in for testing without Sonic Pi: a quiet 440 Hz tone, in real time."""

    def start(self, push):
        def run():
            import time
            t, n = 0, 0
            start = time.monotonic()
            while True:
                s = np.arange(t, t + FRAME) / PHONE_RATE
                push((np.sin(2 * np.pi * 440 * s) * 4000).astype(np.int16))
                t += FRAME; n += 1
                time.sleep(max(0, start + n * FRAME / PHONE_RATE - time.monotonic()))
        threading.Thread(target=run, daemon=True).start()


class LevelMeter:
    """Logs the loudest moment of the outgoing audio every few seconds: silence here means the caller hears nothing."""

    def __init__(self, every_s: float = 5):
        self.every = int(every_s * PHONE_RATE / FRAME)
        self.frames, self.peak = 0, 0

    def __call__(self, frame: np.ndarray):
        self.peak = max(self.peak, int(np.abs(frame.astype(np.int32)).max()))
        self.frames += 1
        if self.frames % self.every == 0:
            db = 20 * np.log10(max(self.peak, 1) / 32768)
            if self.peak < 30:
                level = 'SILENCE (nothing is reaching BlackHole)'
            elif db < -24:
                level = f'{db:.0f} dB, quiet: raise it with  bash run.sh --gain {min(40, round(-12 - db))}'
            else:
                level = f'{db:.0f} dB'
            log.info('music into the call: %s', level)
            self.peak = 0


# ── one call ──────────────────────────────────────────────────────────────────────────────────────

class Line:
    """The single phone line: at most one caller at a time, like the pay phone."""

    def __init__(self, questions, listener, sonic_pi, audio):
        self.questions, self.listener, self.sonic_pi = questions, listener, sonic_pi
        self.ws, self.stream_sid = None, None
        self.loop = None
        self.meter = LevelMeter()
        sonic_pi.on_hangup = self.hang_up
        audio.start(self._from_music)

    @property
    def busy(self):
        return self.ws is not None

    def _from_music(self, frame: np.ndarray):
        """Called from the audio thread with one 20 ms frame; forwards it into the call, if there is one."""
        if self.ws is not None and self.stream_sid and self.loop:
            self.meter(frame)
            payload = base64.b64encode(mulaw_encode(frame)).decode()
            msg = {'event': 'media', 'streamSid': self.stream_sid, 'media': {'payload': payload}}
            asyncio.run_coroutine_threadsafe(self.ws.send_json(msg), self.loop)

    def hang_up(self):
        if self.ws is not None and self.loop:
            log.info('the line goes dead')
            asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop)

    def _asked(self, question: Question, how: str):
        log.info('asked %s (%s)', question.key, how)
        self.sonic_pi.cue('/said', question.key)

    async def handle(self, ws: web.WebSocketResponse):
        self.ws, self.loop = ws, asyncio.get_running_loop()
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                event = json.loads(msg.data)
                kind = event.get('event')
                if kind == 'start':
                    self.stream_sid = event['start']['streamSid']
                    log.info('call from %s', event['start'].get('customParameters', {}).get('from', 'someone'))
                    self.sonic_pi.cue('/call/start')
                elif kind == 'media' and self.listener:
                    heard = self.listener.hear(mulaw_decode(base64.b64decode(event['media']['payload'])))
                    if heard:
                        text, question = heard
                        log.info('heard "%s"', text)
                        if question:
                            self._asked(question, 'voice')
                        else:
                            self.sonic_pi.cue('/unheard', text)
                elif kind == 'dtmf':
                    digit = event['dtmf']['digit']
                    question = next((q for q in self.questions if q.digit == digit), None)
                    if question:
                        self._asked(question, f'key {digit}')
                elif kind == 'stop':
                    break
        finally:
            self.sonic_pi.cue('/call/end')
            self.ws, self.stream_sid = None, None
            log.info('call ended')


# ── the web side Twilio talks to ──────────────────────────────────────────────────────────────────

def make_app(line: Line, public_host: str | None = None, ring_s: float = 0) -> web.Application:
    """ring_s: how long the caller hears real ringing before the line picks up (Twilio waits for our answer)."""

    async def voice(request: web.Request):
        form = await request.post()
        log.info('ringing: a call from %s', form.get('From', 'someone'))
        if not line.busy and ring_s:
            await asyncio.sleep(ring_s)   # unanswered until we reply: the caller hears it ring
        if line.busy:
            twiml = '<Response><Reject reason="busy"/></Response>'
        else:
            host = public_host or request.headers.get('X-Forwarded-Host') or request.host
            caller = form.get('From', '')
            greeting = '<Say voice="Polly.Joanna">%s</Say>' % escape(GREETING) if GREETING else ''
            twiml = ('<Response>%s<Connect><Stream url="wss://%s/media">'
                     '<Parameter name="from" value="%s"/></Stream></Connect><Hangup/></Response>') % (greeting, host, caller)
        return web.Response(text=twiml, content_type='text/xml')

    async def media(request: web.Request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if line.busy:
            await ws.close()
        else:
            log.info('connected: audio stream open')
            await line.handle(ws)
        return ws

    async def alive(request: web.Request):
        return web.Response(text='the line is open\n')

    app = web.Application()
    app.add_routes([web.post('/voice', voice), web.get('/media', media), web.get('/', alive)])
    return app


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', type=int, default=5050)
    parser.add_argument('--host', help='public tunnel host, e.g. abc.trycloudflare.com (run.sh fills this in)')
    parser.add_argument('--model', default=str(HERE / 'model'), help='folder of the Vosk model')
    parser.add_argument('--device', default='BlackHole', help='audio input carrying Sonic Pi (default BlackHole)')
    parser.add_argument('--ring', type=float, default=3, help='seconds of ringing before the line picks up (default 3)')
    parser.add_argument('--gain', type=float, default=0, help='boost Sonic Pi into the call, in dB (e.g. 30)')
    parser.add_argument('--tone', action='store_true', help='test without Sonic Pi: callers hear a tone')
    parser.add_argument('--no-voice', action='store_true', help='keypad only, no speech recognition')
    args = parser.parse_args()
    faulthandler.enable()   # on a hard crash, print where every thread was
    logging.basicConfig(level=logging.INFO, format='%(asctime)s  %(message)s', datefmt='%H:%M:%S')

    questions = load_questions(HERE / 'phrases.txt')
    # Speech recognition is off for now: callers use the keypad digits in phrases.txt.
    # To bring it back, swap these two lines.
    # listener = None if args.no_voice else Listener(Path(args.model), questions)
    listener = None
    sonic_pi = SonicPi()
    await sonic_pi.listen()
    line = Line(questions, listener, sonic_pi, ToneAudio() if args.tone else MacAudio(args.device, gain_db=args.gain))

    runner = web.AppRunner(make_app(line, args.host, args.ring))
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', args.port).start()
    log.info('%d questions · listening on http://127.0.0.1:%d · waiting for a call', len(questions), args.port)
    await asyncio.Event().wait()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
