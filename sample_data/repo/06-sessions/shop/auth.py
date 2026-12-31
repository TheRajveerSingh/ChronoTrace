import secrets

SESSIONS = {}


def log_in(user_id):
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = user_id
    return token


def log_out(token):
    SESSIONS.pop(token, None)
