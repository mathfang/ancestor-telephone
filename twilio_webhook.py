"""Points your Twilio number at this run's tunnel, so there's nothing to paste.

Reads TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and TWILIO_NUMBER from .env next to this file.
Usage: python3 twilio_webhook.py https://abc.trycloudflare.com/voice
Exit codes: 0 updated · 1 Twilio or network error · 2 .env not filled in (run.sh then prints the address to paste).
"""
import base64
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENV = Path(__file__).parent / '.env'
KEYS = ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_NUMBER')


def load_env(path: Path) -> dict[str, str]:
    """KEY=value lines; # comments, blank lines and surrounding quotes ignored."""
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.split('#', 1)[0].strip()
            if '=' in line:
                key, value = line.split('=', 1)
                env[key.strip()] = value.strip().strip('"\'')
    return env


def e164(number: str) -> str:
    """'(510) 555-0123' or '5105550123' -> '+15105550123'."""
    digits = re.sub(r'\D', '', number)
    if len(digits) == 10:
        digits = '1' + digits
    return '+' + digits


class Twilio:
    """The two REST calls this needs: find the number, set its voice webhook."""

    def __init__(self, account_sid: str, auth_token: str):
        self.base = f'https://api.twilio.com/2010-04-01/Accounts/{account_sid}'
        self.auth = 'Basic ' + base64.b64encode(f'{account_sid}:{auth_token}'.encode()).decode()

    def _request(self, path: str, form: dict | None = None) -> dict:
        body = urllib.parse.urlencode(form).encode() if form else None
        request = urllib.request.Request(self.base + path, data=body, headers={'Authorization': self.auth})
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)

    def _number_sid(self, number: str) -> str:
        query = urllib.parse.urlencode({'PhoneNumber': number})
        found = self._request(f'/IncomingPhoneNumbers.json?{query}')['incoming_phone_numbers']
        if not found:
            raise LookupError(f'{number} is not a number on this Twilio account')
        return found[0]['sid']

    def point_voice_at(self, number: str, url: str):
        self._request(f'/IncomingPhoneNumbers/{self._number_sid(number)}.json',
                      {'VoiceUrl': url, 'VoiceMethod': 'POST'})


def main(url: str) -> int:
    env = load_env(ENV)
    if not all(env.get(k) for k in KEYS):
        print('  (No Twilio keys in .env, so Twilio was not updated automatically.)')
        return 2
    number = e164(env['TWILIO_NUMBER'])
    try:
        Twilio(env['TWILIO_ACCOUNT_SID'], env['TWILIO_AUTH_TOKEN']).point_voice_at(number, url)
    except urllib.error.HTTPError as e:
        detail = json.loads(e.read() or b'{}').get('message', e.reason)
        print(f'  Twilio refused the update ({e.code}): {detail}')
        return 1
    except (urllib.error.URLError, LookupError) as e:
        print(f'  Could not update Twilio: {getattr(e, "reason", e)}')
        return 1
    print(f'  Twilio: calls to {number} now come here.')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
