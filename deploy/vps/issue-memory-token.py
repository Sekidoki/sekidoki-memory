import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

env_file = Path(__file__).with_name(".env")

key = next(
    line.split("=", 1)[1]
    for line in env_file.read_text().splitlines()
    if line.startswith("QDRANT_API_KEY=")
)

def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")

header = encode(json.dumps({
    "alg": "HS256",
    "typ": "JWT"
}).encode())

payload = encode(json.dumps({
    "exp": int(time.time()) + 86400,
    "access": [
        {
            "collection": "sekidoki_memory_multilingual_v1",
            "access": "rw"
        }
    ]
}).encode())

message = header + b"." + payload

signature = encode(
    hmac.new(key.encode(), message, hashlib.sha256).digest()
)

print((message + b"." + signature).decode())
