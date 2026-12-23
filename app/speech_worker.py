"""Læser tekst op med Piper. Kører i stemmens eget miljø og taler med hubben gennem speech.py."""
import io
import json
import os
import struct
import sys
import wave

out = os.fdopen(os.dup(1), "wb")
os.dup2(2, 1)  # skriver et bibliotek noget undervejs, må det ikke havne midt i lyden

from piper_tts import PiperVoice, SynthesisConfig  # noqa: E402

voice = PiperVoice.load(sys.argv[1])
for line in sys.stdin:
    try:
        ask = json.loads(line)
        sound = io.BytesIO()
        with wave.open(sound, "wb") as w:
            voice.synthesize_wav(ask["text"], w, syn_config=SynthesisConfig(length_scale=1 / ask["rate"]))
        data = sound.getvalue()
    except Exception as exc:
        print(f"Kunne ikke læse op: {exc!r}", file=sys.stderr, flush=True)
        data = b""
    out.write(struct.pack("<I", len(data)) + data)
    out.flush()
