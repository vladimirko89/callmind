"""CPU streaming ASR for the client's mono PCM16 audio."""
import asyncio
import os
from pathlib import Path

import numpy as np
import sherpa_onnx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

MODEL = Path(os.getenv('LIVE_ASR_MODEL_DIR', '/models/t-one'))
recognizer = sherpa_onnx.OnlineRecognizer.from_t_one_ctc(
    model=str(MODEL / 'model.onnx'), tokens=str(MODEL / 'tokens.txt'),
    num_threads=int(os.getenv('LIVE_ASR_THREADS', '2')), sample_rate=16000,
    enable_endpoint_detection=True,
    rule2_min_trailing_silence=0.8,
)
app = FastAPI()
capacity = asyncio.Semaphore(int(os.getenv('LIVE_ASR_MAX_STREAMS', '6')))


@app.get('/health')
def health():
    return {'ok': True}


@app.websocket('/stream')
async def stream_audio(ws: WebSocket):
    await ws.accept()
    if capacity.locked():
        await ws.close(code=1013, reason='ASR capacity reached')
        return
    async with capacity:
        stream = recognizer.create_stream()
        previous = ''
        awaiting_endpoint = False
        idle_ticks = 0
        try:
            while True:
                try:
                    pcm = await asyncio.wait_for(ws.receive_bytes(), timeout=0.25)
                    awaiting_endpoint = True
                    idle_ticks = 0
                except asyncio.TimeoutError:
                    # Process loopback does not emit buffers while the app is silent.
                    # Feed silence so the recognizer can finalize the last utterance.
                    if not awaiting_endpoint:
                        continue
                    pcm = bytes(8000)  # 250 ms of 16 kHz PCM16 mono
                    idle_ticks += 1
                if len(pcm) < 2 or len(pcm) > 64000 or len(pcm) % 2:
                    await ws.close(code=1003, reason='Expected PCM16 mono, max 2 seconds at 16 kHz')
                    return
                samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.0
                stream.accept_waveform(16000, samples)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                result = recognizer.get_result(stream).strip()
                if result and result != previous:
                    previous = result
                    await ws.send_json({'type': 'partial', 'text': result})
                if recognizer.is_endpoint(stream) or idle_ticks >= 8:
                    if result:
                        await ws.send_json({'type': 'final', 'text': result})
                    recognizer.reset(stream)
                    previous = ''
                    awaiting_endpoint = False
                    idle_ticks = 0
        except WebSocketDisconnect:
            pass
        finally:
            stream.input_finished()
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            result = recognizer.get_result(stream).strip()
            if result:
                try:
                    await ws.send_json({'type': 'final', 'text': result})
                except Exception:
                    pass
