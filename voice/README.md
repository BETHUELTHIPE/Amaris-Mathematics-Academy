# The Amaris voice

George, a British English voice, reads the AI Guide and Amaris Assistant's spoken answers. Bethuel chose
him on 23 December 2026. He runs on our own server in eu-north-1, so there is no fee per answer and no
text leaves AWS for the voice.

- **AI Guide (`/ai-guide`, Listen):** plays recordings kept in `frontend/public/ai-guide`.
- **Amaris Assistant (voice mode):** Claude writes the answer, and this service speaks it a few sentences at a time.
- If either is unavailable, the visitor's device reads the words with its own voice.

## Record the Guide again
Do this after changing any `spoken` text in `frontend/lib/ai-guide-lessons.json`:

```sh
pip install -r voice/requirements.txt
KOKORO_MODEL_DIR=/path/to/models python voice/record_guide.py
```

The recordings use the full model, `kokoro-v1.0.onnx` (SHA-256
`7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5`), from the same place as the two files
in `Dockerfile`. Spoken answers use the smaller `int8` model, which is about three times faster on ARM.

## Switch on spoken answers
1. Build `voice/Dockerfile` for ARM64 and store the image in our private registry in eu-north-1.
2. Add it as a container in the website's ECS task. It needs about 500 MB of memory. Containers in one
   task share `127.0.0.1`, so no port is opened to anyone else. If its files are made read-only, `/tmp`
   must still be writable and allow programs to run, because the speech library is loaded from there.
3. Set `AMARIS_ASSISTANT_VOICE_URL=http://127.0.0.1:8090` on the Django container.

To switch it off, clear `AMARIS_ASSISTANT_VOICE_URL`.

## Licences
The [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) model is Apache 2.0, which allows commercial
use. `phonemizer` and the eSpeak NG library it uses are GPL-3.0. We run them on our own server. Check the
GPL's terms before giving the image to anyone else, for example on Docker Hub.
