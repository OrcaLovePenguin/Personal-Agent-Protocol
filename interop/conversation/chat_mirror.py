"""Stand in for the tested side by saying exactly what the conversation case file says.

The work-path mirror (../work_path/mirror.py) with the conversation steps. It
checks the checker and the case file. It implements no protocol behaviour and is
evidence about no product.
"""

import chat_peer  # Puts the conversation steps into the peer the mirror is built on.
import mirror
import peer

SPECIAL = ("stream", "pages", "upload", "oneOf", "seal")


class Mirror(mirror.Mirror):
    def play(self, connection, step):
        if not any(name in step for name in SPECIAL):
            return super().play(connection, step)
        connection.play(step)

    def records(self):
        role = self.role
        wanted = dict({"$request": self.case["records"][role]}, **self.case.get("others", {}).get(role, {}))
        requests = []
        for name, expected in wanted.items():
            values = {key: self.variables.fill(value) for key, value in expected.items()}
            for key, value in values.items():
                if isinstance(value, dict):
                    values[key] = value["oneOf"][-1] if "oneOf" in value else []
            requests.append(dict(chat_peer.NO_RECORD, requestId=self.variables.get(name, name), **values))
        requests[0].update(self.broken.get("records", {}))
        return {"requests": requests}


def take_pushed(connection, message):
    """A mirrored Host judges nothing it is told; it only remembers a final for its page reads."""
    if message["type"] == "chat.final":
        connection.memory.stream(message["body"]["requestId"])["final"] = message["body"]


mirror.Mirror = Mirror
peer.Connection.check_pushed = take_pushed
mirror.SUPPORTS = ["attachment", "busy", "conversation", "fail", "hold", "long-answer", "long-text", "push",
                   "stop", "work", "worker"]

if __name__ == "__main__":
    mirror.main()
