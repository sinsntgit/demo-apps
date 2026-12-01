"""The answer pickers' Chats filter (report designer, AI Powered BI Assistant, AI report editor): /api/chat/history?conversations=
returns only the person's own questions asked in the chats they picked - however old - and never someone else's, even when
another person's chat id is passed."""
from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login


def test_history_keeps_only_the_picked_chats_and_only_own_questions(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "What is revenue by category?")
    b = ask(client, conn, model, "What is revenue by category?")                  # a second, separate chat
    chat_a, chat_b = a["run"]["conversation_id"], b["run"]["conversation_id"]
    assert chat_a != chat_b
    ask(client, conn, model, "What is revenue by region?", conversation_id=chat_a)

    only_a = client.get(f"/api/chat/history?conversations={chat_a}").json()
    assert only_a and {r["conversation_id"] for r in only_a} == {chat_a} and len(only_a) == 2
    both = client.get(f"/api/chat/history?conversations={chat_a},{chat_b}").json()
    assert {r["conversation_id"] for r in both} == {chat_a, chat_b}
    assert client.get("/api/chat/history?conversations=x,y").json() == []          # nonsense picks nothing, not everything
    assert {r["conversation_id"] for r in client.get(f"/api/chat/history?q=region&conversations={chat_a},{chat_b}").json()} == {chat_a}

    other, uid = _login(client, "chatpick@example.com")                            # another person passing the admin's chat ids
    client.post(f"/api/admin/connections/{conn}/access", headers=H, json={"user_ids": [uid]})
    assert other.get(f"/api/chat/history?conversations={chat_a},{chat_b}").json() == []
    client.delete(f"/api/admin/users/{uid}", headers=H)
