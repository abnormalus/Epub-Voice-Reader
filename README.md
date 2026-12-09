# Epub Voice Reader

A single-book player for Unraid. Put one EPUB in `input/` and the
`kokoro-v1.0.onnx` and `voices-v1.0.bin` files in `models/`.

From the folder containing the Dockerfile, run:

```sh
docker build -t kokoro-reader .
docker run -d --name kokoro-reader --restart unless-stopped \
  --cpus=0.75 -p 8085:8080 \
  -v "$PWD/models:/models:ro" \
  -v "$PWD/input:/input:ro" \
  kokoro-reader
```

Open `http://<Unraid-IP>:8085` on your LAN. Start playback to build a
rolling buffer of about five minutes. The browser keeps downloaded clips
in memory, plays through connectivity interruptions while they last,
and refills when it can reach the server. Keep the player page open.
Resume position is stored in that browser.

The voice dropdown lists every voice in the loaded Kokoro voice pack.
This prototype reads English text, so voices trained for other languages
use English pronunciation and may sound less natural.
Use the voice and chapter dropdowns to switch narration or jump to a chapter
from the EPUB table of contents. Switching voices restarts the current clip
because different voices have different timing.

Kokoro inference uses one ONNX CPU thread. Docker's `--cpus=0.75` caps the
container's CPU budget to 75% of one logical CPU. Adjust it if synthesis
falls behind playback. The five-minute buffer is filled as quickly as that
CPU budget allows.

To inspect the container, run `docker logs kokoro-reader`. To replace it
after a rebuild, run `docker rm -f kokoro-reader` before repeating the
`docker run` command.
