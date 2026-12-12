"""Gemini transport only; QA rules and schema live in sheets_sync.py."""
import base64
import json
import os
import random
import re
import time
from urllib import request, error


class GeminiTemporaryError(RuntimeError):
    pass


def ask_gemini_audio(instructions, path, schema, *, check_deadline=lambda: None):
    # Use inline audio; avoid creating a persistent Files API object.
    if path.stat().st_size > 14_000_000:
        raise RuntimeError('Audio exceeds 14 MB inline limit. Compress locally to MP3 and upload again.')
    import av
    with av.open(str(path), mode='r') as container:
        formats = set(container.format.name.split(','))
        if not container.streams.audio:
            raise RuntimeError('No audio stream found.')
        mime = next((mime for fmt, mime in [('mp3','audio/mp3'), ('wav','audio/wav'),
                    ('flac','audio/flac'), ('aac','audio/aac'), ('ogg','audio/ogg'),
                    ('aiff','audio/aiff')] if fmt in formats), None)
    if mime is None:
        raise RuntimeError('Unsupported direct audio container. Convert locally to MP3 or WAV.')
    check_deadline()
    parts = [{'text': 'Analyze the attached complete call audio using the supplied QA rules.'},
             {'inlineData': {'mimeType': mime, 'data': base64.b64encode(path.read_bytes()).decode('ascii')}}]
    return _generate(instructions, parts, schema, check_deadline)


def ask_gemini(instructions, data, schema, *, check_deadline=lambda: None):
    return _generate(instructions, [{'text': json.dumps(data, ensure_ascii=False)}], schema, check_deadline)


def _generate(instructions, parts, schema, check_deadline):
    key = os.getenv('GEMINI_API_KEY', '').strip()
    model = os.getenv('AUDITIQ_GEMINI_MODEL', 'gemini-3.8-flash').removeprefix('models/')
    if not key or key.startswith('YOUR_'):
        raise RuntimeError('GEMINI_API_KEY missing in .env')
    if not re.fullmatch(r'[A-Za-z0-9._-]+', model):
        raise RuntimeError('Invalid Gemini model name')
    body = {'systemInstruction': {'parts': [{'text': instructions}]},
            'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': {'temperature': 0, 'responseMimeType': 'application/json',
                                 'responseSchema': schema, 'maxOutputTokens': 8192}}
    payload = json.dumps(body).encode()
    if len(payload) > 19_500_000:
        raise RuntimeError('Gemini request exceeds safe inline size. Compress audio locally.')
    req = request.Request('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
                          data=payload, headers={'Content-Type':'application/json', 'x-goog-api-key':key})
    for attempt in range(4):
        check_deadline()
        try:
            with request.urlopen(req, timeout=180) as res:
                result = json.load(res)
            candidate = result['candidates'][0]
            if candidate.get('finishReason') != 'STOP':
                raise RuntimeError('Gemini response incomplete or blocked; review required.')
            text = ''.join(p.get('text','') for p in candidate['content']['parts'] if not p.get('thought'))
            value = json.loads(text)
            if not isinstance(value, dict):
                raise ValueError('Not an object')
            usage = result.get('usageMetadata', {})
            print(f"Gemini completed: input={usage.get('promptTokenCount', '?')} output={usage.get('candidatesTokenCount', '?')}", flush=True)
            return value
        except error.HTTPError as exc:
            code = exc.code
            if code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f'Gemini HTTP {code}; check model, request and credentials.') from None
            retry_after = exc.headers.get('Retry-After', '') if exc.headers else ''
            delay = max(10 * 2**attempt, int(retry_after) if retry_after.isdecimal() else 0)
            if attempt == 3 or delay > 120:
                raise GeminiTemporaryError(f'Gemini HTTP {code}; quota or service unavailable.') from None
            print(f'Gemini HTTP {code}; retry in {delay}s.', flush=True)
        except (error.URLError, TimeoutError):
            if attempt == 3:
                raise GeminiTemporaryError('Gemini connection failed or timed out.') from None
            delay = 10 * 2**attempt
        except (KeyError, IndexError, ValueError, TypeError):
            raise RuntimeError('Gemini did not return a valid structured report.') from None
        time.sleep(delay + random.random())
