"""Terminal WhatsApp chat client (talks to a running server's simulator).

    python -m tests.agents.chat --phone 919900000001 [--url http://localhost:8001]

Type a message and press Enter. Special inputs: /image (send a fake photo), /quit.
"""
from __future__ import annotations

import argparse

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", required=True)
    ap.add_argument("--url", default="http://localhost:8001")
    a = ap.parse_args()
    print(f"Chatting as {a.phone} via {a.url}/simulator (mock mode, no real WhatsApp). /image, /quit\n")
    with httpx.Client(base_url=a.url, timeout=120) as c:
        for m in c.get("/simulator/messages", params={"phone": a.phone}).json():
            who = "you" if m["dir"] == "in" else f"bot[{m.get('kind')}/{m.get('status')}]"
            print(f"{who}: {m['text']}")
        while True:
            try:
                text = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if text in ("/quit", "/exit"):
                break
            if not text:
                continue
            body = {"phone": a.phone, "type": "image"} if text == "/image" else {"phone": a.phone, "text": text}
            r = c.post("/simulator/send", json=body)
            if r.status_code != 200:
                print(f"[error {r.status_code}] {r.text}")
                continue
            for o in r.json()["outbox"]:
                tag = "" if o["kind"] == "text" else f"[{o['kind']}: {o.get('filename') or ''}] "
                print(f"\nbot> {tag}{o['text']}")


if __name__ == "__main__":
    main()
