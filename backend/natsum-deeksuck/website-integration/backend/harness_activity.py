"""Share the gateway's existing per-member text activity and lifecycle view."""


def begin_activity(gateway, owner):
    # All calls and completion callbacks run on the gateway's event loop.
    # No await splits these updates, matching the existing chat counters.
    if not hasattr(gateway, 'active_chat_counts'):
        gateway.active_chat_counts = {}
    if not hasattr(gateway, 'active_chat_owners'):
        gateway.active_chat_owners = set()
    owner = int(owner)
    gateway.active_chat_counts[owner] = gateway.active_chat_counts.get(owner, 0) + 1
    gateway.active_chat_owners.add(owner)
    closed = False

    def finish():
        nonlocal closed
        if closed:
            return
        closed = True
        count = gateway.active_chat_counts.get(owner, 1) - 1
        if count > 0:
            gateway.active_chat_counts[owner] = count
        else:
            gateway.active_chat_counts.pop(owner, None)
            gateway.active_chat_owners.discard(owner)
    return finish
