"""Deliver one composer turn without splitting off or dropping attachments."""


def send_chat_turn(session, text, images):
    # Some text-only sessions lack the images keyword. Never retry an image turn as text.
    if images:
        session.send_user_message(text, images=images)
    else:
        session.send_user_message(text)
