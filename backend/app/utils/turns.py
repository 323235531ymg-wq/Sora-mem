from app.models.conversation import Message


def count_completed_turns(messages: list[Message]) -> int:
    user_count = sum(1 for msg in messages if msg.role == "user")
    assistant_count = sum(1 for msg in messages if msg.role == "assistant")
    return min(user_count, assistant_count)
