import requests, json

invoke_url = "https://integrate.api.nvidia.com/v1/chat/completions"
stream = True

headers = {
    "Authorization": "Bearer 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",
    "Accept": "text/event-stream" if stream else "application/json"
}

payload = {
    "model": "qwen/qwen3-coder-480b-a35b-instruct",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 1024,
    "temperature": 0.6,
    "top_p": 1.0,
    "stream": stream,
}

response = requests.post(invoke_url, headers=headers, json=payload, stream=stream, timeout=60)

if stream:
    for line in response.iter_lines():
        if line and line.startswith(b"data: "):
            data = line[6:].decode("utf-8")
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
                content = chunk["choices"][0].get("delta", {}).get("content", "")
                if content:
                    print(content, end="", flush=True)
            except json.JSONDecodeError:
                pass
    print()
else:
    print(response.json()["choices"][0]["message"]["content"])
