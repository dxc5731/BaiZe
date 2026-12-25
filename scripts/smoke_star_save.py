"""Verify save and starfield readback against a running test backend."""

import argparse
import random
import secrets
from uuid import uuid4

import httpx


MOODS = {
    "xi": "danzhu", "nu": "cangdai", "si": "hupo",
    "you": "shuangyue", "kong": "xuanming", "he": "wenyu",
}


def request(client, method, path, payload=None):
    response = client.request(method, path, json=payload)
    response.raise_for_status()
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        return response.text
    return response.json()["data"]


def register(client):
    credentials = {
        "phone": f"199{random.randrange(100_000_000):08d}",
        "password": secrets.token_hex(12),
    }
    request(client, "POST", "auth/register", {**credentials, "nickname": "保存联调"})
    return request(client, "POST", "auth/login", credentials)["token"]


def verify_diary(client, emotion, color):
    payload = {
        "client_diary_id": str(uuid4()),
        "title": f"保存联调 {emotion}",
        "content": "今天主动记录了一件值得记住的小事。",
        "emotion_type": emotion,
        "mood_color": color,
    }
    star = request(client, "POST", "diaries", payload)
    assert (star["source"], star["color"], star["emotion_type"]) == ("diary", color, emotion)
    assert request(client, "POST", "diaries", payload)["id"] == star["id"]
    messages = request(client, "GET", f"sessions/{star['session_id']}/messages")
    assert messages[0]["content"] == payload["content"]
    return star["id"]


def verify_chat(client, trigger):
    session = request(client, "POST", "sessions/", {"source": "app"})
    path = f"sessions/{session['id']}"
    content = "今天终于做完了复习计划，和朋友散步后很开心。"
    stream = request(client, "POST", f"{path}/messages", {"content": content, "trigger_source": trigger})
    assert "event: text_delta" in stream and "event: message_end" in stream
    saved = request(client, "POST", f"{path}/close")
    assert saved["archived"] and saved["star_id"]
    assert request(client, "POST", f"{path}/close")["star_id"] == saved["star_id"]
    assert any(message["content"] == content for message in request(client, "GET", f"{path}/messages"))
    return saved["star_id"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/api/v1/")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/") + "/"
    with httpx.Client(base_url=base_url, timeout=60) as client:
        token = register(client)
        other_token = register(client)
        client.headers["Authorization"] = f"Bearer {token}"
        diary_ids = [verify_diary(client, emotion, color) for emotion, color in MOODS.items()]
        chat_ids = [verify_chat(client, source) for source in ("companion_inline", "normal")]
        empty = request(client, "POST", "sessions/", {"source": "app"})
        assert not request(client, "POST", f"sessions/{empty['id']}/close")["archived"]
        stars = request(client, "GET", "stars")
        assert set(diary_ids + chat_ids) <= {star["id"] for star in stars}
        client.headers["Authorization"] = f"Bearer {other_token}"
        assert client.get(f"stars/{diary_ids[0]}").status_code == 404
    print("PASS: five emotions and calm, two chat entries, idempotency, readback, empty session and account isolation")


if __name__ == "__main__":
    main()
