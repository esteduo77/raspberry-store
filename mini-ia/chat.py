#!/usr/bin/env python3
"""Discussion avec la mini IA dans le terminal."""
import json
import os
import urllib.request

URL = os.environ.get("MINI_IA_URL", "http://127.0.0.1:8080") + "/v1/chat/completions"
SYSTEM = {"role": "system", "content": "Tu es un assistant utile. Réponds en français, brièvement."}


def ask(messages):
    body = json.dumps({"messages": messages, "stream": True, "max_tokens": 400,
                       "temperature": 0.7, "top_p": 0.8, "presence_penalty": 1.5}).encode()
    req = urllib.request.Request(URL, body, {"Content-Type": "application/json"})
    answer = ""
    with urllib.request.urlopen(req, timeout=600) as resp:
        for line in resp:
            if not line.startswith(b"data: ") or line.strip() == b"data: [DONE]":
                continue
            choices = json.loads(line[6:]).get("choices") or [{}]
            text = choices[0].get("delta", {}).get("content") or ""
            print(text, end="", flush=True)
            answer += text
    print()
    return answer


history = []
print("Mini IA (/new pour recommencer, /quit pour sortir)")
while True:
    try:
        question = input("\nVous > ").strip()
    except (EOFError, KeyboardInterrupt):
        break
    if question == "/quit":
        break
    if question == "/new":
        history = []
    elif question:
        history = history[-6:] + [{"role": "user", "content": question}]
        try:
            history.append({"role": "assistant", "content": ask([SYSTEM] + history)})
        except OSError as error:
            history.pop()
            print(f"Erreur : {error} (le service démarre peut-être encore)")
