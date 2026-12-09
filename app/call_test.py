"""One controlled test call; never invoked by the routine notification worker."""
import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

from app.telephone import CallResult, MockTelephoneProvider, message


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class TwilioControlledProvider:
    """Single POST, no retries; response only establishes provider acceptance."""
    def __init__(self, account, token, caller, recipient, language):
        self.account, self.token, self.caller = account, token, caller
        self.recipient, self.language = recipient, language

    def call(self, spoken_message):
        voice = 'Google.ta-IN-Standard-C' if self.language == 'tamil' else 'Google.en-IN-Standard-A'
        lang = 'ta-IN' if self.language == 'tamil' else 'en-IN'
        twiml = f'<Response><Say voice="{voice}" language="{lang}">{escape(spoken_message)}</Say></Response>'
        payload = urllib.parse.urlencode({'To': self.recipient, 'From': self.caller, 'Twiml': twiml}).encode()
        url = f'https://api.twilio.com/2010-04-01/Accounts/{self.account}/Calls.json'
        credentials = base64.b64encode(f'{self.account}:{self.token}'.encode()).decode()
        request = urllib.request.Request(url, data=payload, headers={'Authorization': f'Basic {credentials}'}, method='POST')
        try:
            with urllib.request.build_opener(_NoRedirect).open(request, timeout=15) as response:
                value = json.load(response)
            sid = value.get('sid')
            if not isinstance(sid, str) or not re.fullmatch(r'CA[0-9a-fA-F]{32}', sid):
                return CallResult('UNKNOWN_OUTCOME', 'twilio', 'Provider response could not be verified')
            return CallResult('CALL_INITIATED', 'twilio', 'Accepted by provider; final call status is not known', sid)
        except urllib.error.HTTPError as exc:
            # A server error may have occurred after acceptance. Never repeat automatically.
            state = 'FAILED' if 400 <= exc.code < 500 else 'UNKNOWN_OUTCOME'
            return CallResult(state, 'twilio', f'Provider returned HTTP {exc.code}')
        except Exception:
            return CallResult('UNKNOWN_OUTCOME', 'twilio', 'Provider outcome could not be determined')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Simulate a call or explicitly place exactly one consented test call')
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--consent', action='store_true', help='Confirm the test recipient has consented')
    parser.add_argument('--recipient', help='Allowlisted Indian mobile in E.164 format')
    parser.add_argument('--language', choices=['english', 'tamil'], default='english')
    parser.add_argument('--outcome', choices=['completed', 'no_answer', 'failed'], default='completed')
    args = parser.parse_args(argv)
    spoken = message({'category':'WATER', 'location':'B Block'}, args.language)
    if not args.live:
        result = MockTelephoneProvider(args.outcome).call(spoken)
        print(f'{result.provider}: {result.status} ({result.detail})')
        print(spoken)
        return 0
    allowlist = {v.strip() for v in os.getenv('SARE_TEST_RECIPIENT_ALLOWLIST', '').split(',') if v.strip()}
    if (os.getenv('SARE_LIVE_CALL_OPT_IN') != 'YES' or not args.consent or
            not args.recipient or not re.fullmatch(r'\+91[6-9]\d{9}', args.recipient) or args.recipient not in allowlist):
        print('Live call blocked: explicit opt-in, consent and an allowlisted Indian mobile are required.', file=sys.stderr)
        return 2
    account = os.getenv('TWILIO_ACCOUNT_SID', '')
    token = os.getenv('TWILIO_AUTH_TOKEN', '')
    caller = os.getenv('TWILIO_FROM_NUMBER', '')
    if not re.fullmatch(r'AC[0-9a-fA-F]{32}', account) or not token or not re.fullmatch(r'\+(?!91)[1-9]\d{7,14}', caller):
        print('Live call blocked: configure Twilio credentials and an eligible non-Indian E.164 caller ID.', file=sys.stderr)
        return 2
    result = TwilioControlledProvider(account, token, caller, args.recipient, args.language).call(spoken)
    print(f'{result.provider}: {result.status} ({result.detail})')
    if result.provider_call_id:
        print('Provider call ID:', result.provider_call_id)
    return 0 if result.status == 'CALL_INITIATED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
