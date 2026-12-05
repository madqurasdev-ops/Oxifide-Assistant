"""Fake voice-wake (stdlib-only MCP like va_voice.wake_server): every wake.set_enabled(true) after the first one
counts as a re-arm; the first arm 'hears' «Артём» and a recorded command (events of the real wake_server: voice/wake,
then voice/vad {state: silence, utterance_id, duration_s}; the audio itself stays in the voice module)."""
import json
import os
import sys
import threading
import time

arms = 0
lock = threading.Lock()


def send(msg):
    with lock:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def emit(event, **data):
    send({"jsonrpc": "2.0", "method": "notifications/message",
          "params": {"level": "info", "data": json.dumps({"event": event, **data}, ensure_ascii=False)}})


def detect():
    time.sleep(0.2)
    emit("voice/wake", phrase="артём", score=0.97, utterance_id="u1")
    emit("voice/vad", state="silence", utterance_id="u1", duration_s=1.0)


for line in sys.stdin:
    msg = json.loads(line)
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        continue
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "va-voice-wake", "version": "0"}}
    elif method == "tools/list":
        result = {"tools": []}
    elif method == "tools/call":
        name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
        if name == "env":
            out = {"value": os.environ.get(args.get("name") or "")}
        else:
            if name == "wake.set_enabled" and args.get("enabled"):
                arms += 1
                if arms == 1:
                    threading.Thread(target=detect, daemon=True).start()
            out = {"enabled": bool(args.get("enabled"))} if name == "wake.set_enabled" else {"arms": arms}
        result = {"content": [{"type": "text", "text": json.dumps(out)}], "structuredContent": out, "isError": False}
    else:
        result = {}
    send({"jsonrpc": "2.0", "id": mid, "result": result})
