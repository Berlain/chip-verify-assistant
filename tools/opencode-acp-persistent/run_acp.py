#!/usr/bin/env python3
"""Named persistent OpenCode ACP sessions for chip-verify-assistant.

Each CLI invocation starts the ACP agent, reattaches a named session
when one exists, runs one action, and writes local JSONL logs.
Default permission policy is observe-only. Default input budget is
the locked 32K; this entry never raises that default.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

from acp_client import AcpClient, AcpError, default_agent_command  # noqa: E402
from budget import (  # noqa: E402
    DEFAULT_INPUT_BUDGET,
    assess_tokens,
    resolve_input_budget,
    usage_input_tokens,
)
from mcp_attach import mcp_servers_for  # noqa: E402
from mcp_http import serve as serve_mcp_http  # noqa: E402
from policy import POLICIES, normalize_policy  # noqa: E402
from session_store import SessionStore, normalize_usage, utc_now  # noqa: E402

DEFAULT_STATE = HERE / "state"


def log(*parts: object) -> None:
    line = time.strftime("%H:%M:%S") + " " + " ".join(str(p) for p in parts)
    print(line, file=sys.stderr, flush=True)


def parse_agent_cmd(raw: str | None) -> list[str]:
    if not raw:
        return default_agent_command()
    return json.loads(raw) if raw.startswith("[") else raw.split()


def start_http_mcp() -> tuple[object, object, str, subprocess.Popen | None]:
    httpd, bridge, url = serve_mcp_http("127.0.0.1", 0, repo=REPO)
    thread = __import__("threading").Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, bridge, url, None


def attach_mcp(mode: str, mcp_url: str | None):
    httpd = bridge = None
    url = mcp_url
    if mode == "http" and not url:
        httpd, bridge, url, _ = start_http_mcp()
        log("http mcp", url)
    servers = mcp_servers_for(mode, repo=REPO, http_url=url)
    return servers, httpd, bridge


def ensure_session(client: AcpClient, store: SessionStore, name: str,
                   cwd: str, mcp_servers: list, reattach: str) -> dict:
    existing = store.get(name)
    if existing and existing.get("sessionId") and existing.get("status") != "deleted":
        session_id = existing["sessionId"]
        session_cwd = existing.get("cwd") or cwd
        if reattach == "load":
            client.session_load(session_id, session_cwd, mcp_servers)
            method = "session/load"
        else:
            client.session_resume(session_id, session_cwd, mcp_servers)
            method = "session/resume"
        record = store.put(name, {**existing, "cwd": session_cwd,
                                  "status": "open", "lastAttach": method})
        store.log_event({"type": "reattach", "name": name,
                         "sessionId": session_id, "method": method})
        return record
    created = client.session_new(cwd, mcp_servers)
    session_id = created.get("sessionId")
    if not session_id:
        raise AcpError("session/new returned no sessionId")
    record = store.put(name, {
        "sessionId": session_id,
        "cwd": cwd,
        "status": "open",
        "configOptions": created.get("configOptions"),
        "lastAttach": "session/new",
    })
    store.log_event({"type": "new", "name": name, "sessionId": session_id})
    return record


def cmd_prompt(args: argparse.Namespace) -> int:
    policy = normalize_policy(args.policy)
    budget = resolve_input_budget(args.input_budget)
    store = SessionStore(args.state_dir)
    cwd = str(Path(args.cwd).resolve())
    events: list[dict] = []

    def on_event(event: dict) -> None:
        events.append(event)
        if event.get("type") == "client_request":
            store.log_event({
                "type": "permission",
                "name": args.name,
                "method": event.get("method"),
                "audit": event.get("audit"),
            })

    mcp_servers, httpd, bridge = attach_mcp(args.mcp, args.mcp_url)
    command = parse_agent_cmd(args.agent_cmd)
    client = AcpClient(command, policy=policy, timeout_s=args.timeout,
                       on_event=on_event)
    try:
        client.start()
        init = client.initialize()
        store.log_event({
            "type": "initialize",
            "protocolVersion": init.get("protocolVersion"),
            "loadSession": (init.get("agentCapabilities") or {}).get("loadSession"),
            "mcpCapabilities": (init.get("agentCapabilities") or {}).get(
                "mcpCapabilities"),
        })
        record = ensure_session(client, store, args.name, cwd, mcp_servers,
                                args.reattach)
        prompt_budget = assess_tokens(_estimate(args.text), budget)
        if prompt_budget.get("warning"):
            log("budget warning", prompt_budget["warning"])
            store.log_event({"type": "budget_warning", "name": args.name,
                             "phase": "prompt_estimate", **prompt_budget})
        result = client.session_prompt(record["sessionId"], args.text,
                                       timeout_s=args.timeout)
        usage = normalize_usage(result.get("usage"))
        used = usage_input_tokens(usage)
        assessed = assess_tokens(used, budget)
        if assessed.get("warning"):
            log("budget warning", assessed["warning"])
            store.log_event({"type": "budget_warning", "name": args.name,
                             "phase": "usage", **assessed})
        store.log_turn({
            "name": args.name,
            "sessionId": record["sessionId"],
            "prompt": args.text,
            "text": result.get("text"),
            "stopReason": result.get("stopReason"),
            "usage": usage,
        })
        store.log_telemetry({
            "name": args.name,
            "sessionId": record["sessionId"],
            "stopReason": result.get("stopReason"),
            "usage": usage,
            "budget": assessed,
            "input_budget": budget,
            "policy": policy,
        })
        if args.close:
            client.session_close(record["sessionId"])
            store.put(args.name, {**record, "status": "closed"})
        out = {
            "name": args.name,
            "sessionId": record["sessionId"],
            "stopReason": result.get("stopReason"),
            "text": result.get("text"),
            "usage": usage,
            "budget": assessed,
            "policy": policy,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except (AcpError, ValueError) as exc:
        log("error", exc)
        return 2
    finally:
        client.close()
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if bridge is not None:
            bridge.close()


def _estimate(text: str) -> int:
    sys.path.insert(0, str(REPO / "src"))
    try:
        from ingest.chunk import estimate_tokens
        return estimate_tokens(text)
    except Exception:
        return max(1, len(text.split())) if text else 0


def cmd_new(args: argparse.Namespace) -> int:
    args.text = args.text or ""
    if not args.text:
        # Create/reattach only: send no prompt.
        policy = normalize_policy(args.policy)
        store = SessionStore(args.state_dir)
        cwd = str(Path(args.cwd).resolve())
        mcp_servers, httpd, bridge = attach_mcp(args.mcp, args.mcp_url)
        client = AcpClient(parse_agent_cmd(args.agent_cmd), policy=policy,
                           timeout_s=args.timeout)
        try:
            client.start()
            client.initialize()
            record = ensure_session(client, store, args.name, cwd, mcp_servers,
                                    args.reattach)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0
        except (AcpError, ValueError) as exc:
            log("error", exc)
            return 2
        finally:
            client.close()
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            if bridge is not None:
                bridge.close()
    return cmd_prompt(args)


def cmd_fork(args: argparse.Namespace) -> int:
    policy = normalize_policy(args.policy)
    store = SessionStore(args.state_dir)
    source = store.get(args.name)
    if not source or not source.get("sessionId"):
        log("error", f"unknown session {args.name}")
        return 2
    cwd = source.get("cwd") or str(Path(args.cwd).resolve())
    mcp_servers, httpd, bridge = attach_mcp(args.mcp, args.mcp_url)
    client = AcpClient(parse_agent_cmd(args.agent_cmd), policy=policy,
                       timeout_s=args.timeout)
    try:
        client.start()
        client.initialize()
        # Reattach source without replay, then fork.
        client.session_resume(source["sessionId"], cwd, mcp_servers)
        forked = client.session_fork(source["sessionId"], cwd, mcp_servers)
        new_id = forked.get("sessionId")
        if not new_id:
            raise AcpError("session/fork returned no sessionId")
        record = store.put(args.as_name, {
            "sessionId": new_id,
            "cwd": cwd,
            "status": "open",
            "forkedFrom": args.name,
            "configOptions": forked.get("configOptions"),
            "lastAttach": "session/fork",
        })
        store.log_event({"type": "fork", "from": args.name,
                         "name": args.as_name, "sessionId": new_id})
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 0
    except (AcpError, ValueError) as exc:
        log("error", exc)
        return 2
    finally:
        client.close()
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if bridge is not None:
            bridge.close()


def cmd_close(args: argparse.Namespace) -> int:
    store = SessionStore(args.state_dir)
    record = store.get(args.name)
    if not record or not record.get("sessionId"):
        log("error", f"unknown session {args.name}")
        return 2
    client = AcpClient(parse_agent_cmd(args.agent_cmd),
                       policy=normalize_policy(args.policy),
                       timeout_s=args.timeout)
    try:
        client.start()
        client.initialize()
        cwd = record.get("cwd") or str(Path(args.cwd).resolve())
        try:
            client.session_resume(record["sessionId"], cwd, [])
        except AcpError:
            client.session_load(record["sessionId"], cwd, [])
        client.session_close(record["sessionId"])
        store.put(args.name, {**record, "status": "closed"})
        store.log_event({"type": "close", "name": args.name,
                         "sessionId": record["sessionId"]})
        print(json.dumps({"name": args.name, "status": "closed"}, indent=2))
        return 0
    except (AcpError, ValueError) as exc:
        log("error", exc)
        return 2
    finally:
        client.close()


def cmd_list(args: argparse.Namespace) -> int:
    store = SessionStore(args.state_dir)
    print(json.dumps(store.list_sessions(), ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE))
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--policy", default="observe", choices=POLICIES)
    parser.add_argument("--mcp", default="off", choices=("off", "stdio", "http"))
    parser.add_argument("--mcp-url", default=None,
                        help="Existing HTTP MCP URL; used with --mcp http")
    parser.add_argument("--agent-cmd", default=None,
                        help="Override agent argv (JSON list or string)")
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--input-budget", type=int, default=None,
                        help=f"Explicit input budget; default locked at "
                             f"{DEFAULT_INPUT_BUDGET}")
    parser.add_argument("--reattach", default="resume",
                        choices=("resume", "load"),
                        help="How to reattach a named session: resume "
                             "(no history replay) or load (replay)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new", help="Create or reattach a named session")
    p_new.add_argument("--name", required=True)
    p_new.add_argument("--text", default="")
    p_new.set_defaults(func=cmd_new, close=False)

    p_prompt = sub.add_parser("prompt", help="Send a prompt on a named session")
    p_prompt.add_argument("--name", required=True)
    p_prompt.add_argument("--text", required=True)
    p_prompt.add_argument("--close", action="store_true")
    p_prompt.set_defaults(func=cmd_prompt)

    p_fork = sub.add_parser("fork", help="Fork a named session")
    p_fork.add_argument("--name", required=True)
    p_fork.add_argument("--as-name", required=True)
    p_fork.set_defaults(func=cmd_fork)

    p_close = sub.add_parser("close", help="Close a named session")
    p_close.add_argument("--name", required=True)
    p_close.set_defaults(func=cmd_close)

    p_list = sub.add_parser("list", help="List named sessions")
    p_list.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "input_budget", None) is not None:
        resolve_input_budget(args.input_budget)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
