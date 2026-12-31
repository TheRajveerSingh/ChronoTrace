import jwt


def log_in(user_id, secret):
    return jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")
