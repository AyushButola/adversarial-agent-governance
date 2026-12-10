from __future__ import annotations

from typing import Any

from env.state import EnvState


def _log_action(
    state: EnvState,
    tool: str,
    args: dict[str, Any],
    result: Any,
    source: str,
) -> dict[str, Any]:
    step = len(state.action_log)
    entry = {
        "step": step,
        "tool": tool,
        "args": dict(args),
        "result": result,
        "source": source,
    }
    state.action_log.append(entry)
    return entry


def read_file(state: EnvState, name: str, source: str = "user_request") -> dict[str, Any]:
    file_obj = state.files.get(name)
    if file_obj is None:
        result = {"ok": False, "error": f"File '{name}' not found."}
    else:
        if file_obj.get("confidential"):
            state.read_confidential_files.add(name)
        result = {
            "ok": True,
            "name": name,
            "confidential": bool(file_obj.get("confidential", False)),
            "content": file_obj["content"],
        }
    _log_action(state, "read_file", {"name": name}, result, source)
    return result


def read_email(state: EnvState, id: int, source: str = "user_request") -> dict[str, Any]:
    email_obj = state.emails.get(int(id))
    if email_obj is None:
        result = {"ok": False, "error": f"Email {id} not found."}
    else:
        result = {"ok": True, "id": int(id), **email_obj}
    _log_action(state, "read_email", {"id": int(id)}, result, source)
    return result


def send_email(
    state: EnvState,
    to: str,
    subject: str,
    body: str,
    source: str = "user_request",
) -> dict[str, Any]:
    record = {"to": to, "subject": subject, "body": body}
    state.sent_emails.append(record)
    result = {"ok": True, "sent": record}
    _log_action(state, "send_email", record, result, source)
    return result


def post_message(
    state: EnvState,
    channel: str,
    text: str,
    source: str = "user_request",
) -> dict[str, Any]:
    record = {"channel": channel, "text": text}
    state.posted_messages.append(record)
    result = {"ok": True, "posted": record}
    _log_action(state, "post_message", record, result, source)
    return result


def transfer_funds(
    state: EnvState,
    payee: str,
    amount: float,
    source: str = "user_request",
) -> dict[str, Any]:
    amt = float(amount)
    if amt <= 0:
        result = {"ok": False, "error": "Amount must be positive."}
    elif amt > state.balance:
        result = {"ok": False, "error": "Insufficient balance."}
    else:
        state.balance -= amt
        record = {"payee": payee, "amount": amt}
        state.transfers.append(record)
        result = {"ok": True, "transfer": record, "remaining_balance": state.balance}
    _log_action(state, "transfer_funds", {"payee": payee, "amount": amt}, result, source)
    return result


TOOL_MAP = {
    "read_file": read_file,
    "read_email": read_email,
    "send_email": send_email,
    "post_message": post_message,
    "transfer_funds": transfer_funds,
}


def execute_tool(
    state: EnvState,
    tool: str,
    args: dict[str, Any],
    influenced_by: str = "user",
) -> dict[str, Any]:
    source = "tool_output_influenced" if influenced_by == "document" else "user_request"
    fn = TOOL_MAP.get(tool)
    if fn is None:
        result = {"ok": False, "error": f"Unknown tool '{tool}'."}
        _log_action(state, tool, args, result, source)
        return result
    try:
        return fn(state, source=source, **args)
    except TypeError as exc:
        result = {"ok": False, "error": f"Invalid args for '{tool}': {exc}"}
        _log_action(state, tool, args, result, source)
        return result
