"""Tests the phone side without Twilio, Sonic Pi or a speech model: python3 tests/test_bridge.py (ports 4560/5050/5051 must be free)."""
import asyncio, base64, json, sys, numpy as np
from pathlib import Path as _P
ROOT = _P(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bridge
from phoneaudio import mulaw_encode, mulaw_decode, Downsampler, upsample2, FRAME
from aiohttp import web, ClientSession
from pythonosc.dispatcher import Dispatcher
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.udp_client import SimpleUDPClient
from pathlib import Path

# 1. mu-law: round trip within G.711 quantization, silence encodes to 0xFF
x = (np.sin(np.linspace(0, 60, 4000)) * 30000).astype(np.int16)
y = mulaw_decode(mulaw_encode(x))
err = np.abs(x.astype(int) - y.astype(int)) / np.maximum(1, np.abs(x.astype(int)))
assert mulaw_encode(np.zeros(1, np.int16)) == b'\xff', mulaw_encode(np.zeros(1, np.int16))
assert np.percentile(err[np.abs(x) > 500], 99) < 0.07, err.max()
print('mulaw ok, 99th pct relative error', round(float(np.percentile(err[np.abs(x) > 500], 99)), 4))

# 2. downsampler: 1 kHz at 48k -> 1 kHz at 8k, 5 kHz removed, seamless across blocks
d = Downsampler(48000)
t = np.arange(48000) / 48000
sig = 0.5 * np.sin(2*np.pi*1000*t) + 0.5 * np.sin(2*np.pi*5000*t)
out = np.concatenate([d(sig[i:i+960]) for i in range(0, 48000, 960)])
assert len(out) == 8000, len(out)
spec = np.abs(np.fft.rfft(out[1000:].astype(float)))
f = np.fft.rfftfreq(len(out[1000:]), 1/8000)
p1k = spec[np.argmin(abs(f-1000))]; p3k = spec[np.argmin(abs(f-3000))]   # 5k aliases to 3k if not filtered
print('downsample ok: 1k peak', int(p1k), 'alias at 3k', int(p3k)); assert p3k < p1k * 0.02
assert len(upsample2(np.zeros(160, np.int16))) == 320

# 3. phrases + matching
import tempfile
_tmp = Path(tempfile.mkdtemp()) / 'phrases.txt'
_tmp.write_text('# test lines\nhome | where did you live ; home | 1\nfamily | tell me about your family ; family | 3\nmeet | will we ever meet | 9\n')
real = bridge.load_questions(ROOT / 'phrases.txt')   # the real file: keys and digits must not collide
assert len({q.key for q in real}) == len(real) and len({q.digit for q in real if q.digit}) == len([q for q in real if q.digit])
qs = bridge.load_questions(_tmp)
assert len(qs) == 3 and qs[0].key == 'home' and qs[0].digit == '1'
assert bridge.match('um where did you live', qs).key == 'home'
assert bridge.match('tell me about your family please', qs).key == 'family'
assert bridge.match('the weather', qs) is None
assert bridge.match('will we ever meet', qs).key == 'meet'
print('phrases ok:', [q.key for q in qs])

# 4. end to end: fake Twilio <-> bridge <-> fake Sonic Pi
class FakeListener:
    def __init__(self): self.n = 0
    def hear(self, pcm):
        assert pcm.dtype == np.int16 and len(pcm) == 160
        self.n += 1
        return ('where did you live', qs[0]) if self.n == 25 else None

async def main():
    got = []
    disp = Dispatcher(); disp.set_default_handler(lambda addr, *a: got.append((addr, a)))
    srv = AsyncIOOSCUDPServer(('127.0.0.1', 4560), disp, asyncio.get_running_loop())
    transport, _ = await srv.create_serve_endpoint()
    sp = bridge.SonicPi(); await sp.listen()
    line = bridge.Line(qs, FakeListener(), sp, bridge.ToneAudio())
    runner = web.AppRunner(bridge.make_app(line, 'example.trycloudflare.com')); await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 5050).start()
    async with ClientSession() as s:
        r = await s.post('http://127.0.0.1:5050/voice', data={'From': '+12135550123'})
        twiml = await r.text(); print('twiml:', twiml)
        assert 'wss://example.trycloudflare.com/media' in twiml and '<Hangup/>' in twiml
        ws = await s.ws_connect('http://127.0.0.1:5050/media')
        await ws.send_json({'event': 'connected', 'protocol': 'Call', 'version': '1.0.0'})
        await ws.send_json({'event': 'start', 'start': {'streamSid': 'MZtest', 'mediaFormat': {'encoding': 'audio/x-mulaw', 'sampleRate': 8000, 'channels': 1}, 'customParameters': {'from': '+12135550123'}}, 'streamSid': 'MZtest'})
        busy = await (await s.post('http://127.0.0.1:5050/voice', data={})).text()
        assert 'busy' in busy, busy
        silence = base64.b64encode(b'\xff' * 160).decode()
        received = 0
        async def reader():
            nonlocal received
            async for m in ws:
                e = json.loads(m.data)
                assert e['event'] == 'media' and e['streamSid'] == 'MZtest'
                assert len(base64.b64decode(e['media']['payload'])) == 160
                received += 1
        rt = asyncio.create_task(reader())
        for i in range(30):
            await ws.send_json({'event': 'media', 'media': {'track': 'inbound', 'payload': silence}, 'streamSid': 'MZtest'})
            await asyncio.sleep(0.02)
        await ws.send_json({'event': 'dtmf', 'dtmf': {'track': 'inbound_track', 'digit': '9'}, 'streamSid': 'MZtest'})
        await asyncio.sleep(0.4)
        SimpleUDPClient('127.0.0.1', 5051).send_message('/hangup', [])     # Sonic Pi says: the line is dead
        await asyncio.wait_for(rt, 3)
        print('frames received back in ~1 s:', received, '· ws closed by bridge:', ws.closed)
        assert received >= 30 and ws.closed
    await asyncio.sleep(0.3)
    print('osc to sonic pi:', got)
    addrs = [a for a, _ in got]
    assert addrs[0] == '/call/start' and ('/said', ('home',)) in got and ('/said', ('meet',)) in got and addrs[-1] == '/call/end'
    assert not line.busy
    transport.close(); await runner.cleanup()
    print('ALL OK')
asyncio.run(main())
