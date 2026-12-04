# WILL WE EVER MEET? — the telephone line

Someone dials your Twilio number from any phone and hears whatever Sonic Pi is playing. This folder only connects Sonic Pi to the phone. The music is yours.

```
caller's phone ──► Twilio ──► run.sh ──► bridge.py ──► Sonic Pi ──► BlackHole ──► bridge.py ──► back into the call
```

| file | what it does |
|---|---|
| `bridge.py`, `phoneaudio.py` | the phone line: Twilio audio in and out, hearing the caller, messages to Sonic Pi |
| `telephone.rb` | the whole piece in Sonic Pi: the music, nainai's and mom's voices, and the call logic |
| `audio/` | the voice clips `telephone.rb` plays |
| `twilio_webhook.py`, `.env` | points your Twilio number at each run's address, so there's nothing to paste |
| `phrases.txt` | the voice lines (and keypad digits) the bridge listens for: you write these |
| `setup.sh`, `run.sh` | install once; open the line |

## Once

1. In Terminal: `cd ~/Developer/ancestor-telephone && bash setup.sh`
   This installs cloudflared, BlackHole (a virtual audio cable), Sonic Pi, the Python packages and the speech model. BlackHole asks for your Mac password and may need one restart before it shows up.
2. **Send Sonic Pi into the phone.** Open **Audio MIDI Setup** (Spotlight). Click **+** → **Create Multi-Output Device**, then tick **BlackHole 2ch** and your speakers or headphones. Choose that device in System Settings → Sound → Output. Now you hear Sonic Pi and so does the caller. Keep the Mac's volume up, since the call gets what BlackHole gets.

## Every time

1. Sonic Pi open, with `run_file File.expand_path("~/Developer/ancestor-telephone/telephone.rb")` run in a buffer.
2. In Terminal: `cd ~/Developer/ancestor-telephone && bash run.sh`
3. Twilio is pointed at the new address automatically if `.env` has your Twilio keys (`open -e .env`, values from the Twilio Console home page). Without them, run.sh prints the `…trycloudflare.com/voice` address to paste into Twilio → **Phone Numbers → your number → Voice → "A call comes in" → Webhook, HTTP POST**.
4. Call the number. Terminal shows each call, what it heard, and what it told Sonic Pi.

**For days at a time** (the Mac mini): run `bash keepalive.sh` instead of `run.sh`. It keeps the Mac awake, reopens the line by itself if the tunnel or bridge ever drops, and logs everything to `line.log`. Ctrl-C stops it.

`bash run.sh --tone` plays a test tone into the call instead of Sonic Pi. `bash run.sh --no-voice` listens for keypad digits only.

## What the bridge tells Sonic Pi (OSC)

OSC is just short messages sent between programs on the Mac. Your code can use them or ignore them. To react to one, `sync` on its name.

| message | when |
|---|---|
| `/osc*/call/start` | someone picked up |
| `/osc*/said` | they said one of your voice lines or pressed its digit; the value is its key from `phrases.txt` |
| `/osc*/unheard` | they said something that isn't in `phrases.txt`; the value is the words heard |
| `/osc*/call/end` | they hung up |

To end the call from Sonic Pi, send `/hangup` to `localhost`, port `5051`.
In Sonic Pi, Preferences → IO: incoming OSC has to be on for the first four messages.

## Notes

- One caller at a time, like a pay phone. A second caller hears busy.
- A phone line carries about 300–3400 Hz (8 kHz, mu-law): sound below or above that doesn't reach the caller.
- `python3 tests/test_bridge.py` checks the phone side without Twilio or Sonic Pi.
