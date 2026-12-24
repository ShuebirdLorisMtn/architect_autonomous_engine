#!/usr/bin/env python3
"""Launch an isolated, disposable, offline test instance of The Architect.

This is for interactive inspection only. It uses a temporary SQLite database,
a generated session-only owner token, the offline model fallback, and no scheduler.
The emergency stop remains enabled, so external actions stay blocked.
"""
from __future__ import annotations

import argparse
import os
import secrets
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT))

from architect.config import SETTINGS
from architect.orchestrator import AgencyManager
from architect.server import ArchitectHTTPServer, make_handler
from architect.store import Store


class OfflineTestModel:
    """Deterministic offline model stub; never makes a network request."""

    connected = False
    base = ""
    name = "offline-test"
    key = ""

    def complete(self, system: str, prompt: str, timeout: int = 90):
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1",
                        help="Bind address. Keep loopback for local use; only use 0.0.0.0 behind a private authenticated port forward.")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--token-file",
                        help="Write the generated owner token to a private file instead of printing it.")
    args = parser.parse_args()

    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    owner_token = secrets.token_urlsafe(36)
    object.__setattr__(SETTINGS, "owner_token", owner_token)

    with tempfile.TemporaryDirectory(prefix="architect-safe-test-") as temporary:
        root = Path(temporary)
        store = Store(root / "architect-test.sqlite3")
        manager = AgencyManager(
            store=store,
            model=OfflineTestModel(),
            workspace=root / "workspaces",
        )

        # Clearly labelled fixtures, containing no fabricated sources, customers,
        # suppliers, transactions, revenue, or business claims.
        project = manager.create_project(
            "TEST ONLY — specialist coordination",
            "Exercise the Chief Architect and 12 specialist workstreams using "
            "offline planning. This is not a real business and has no live "
            "customers, external services, or approved spending.",
        )
        opportunity = manager.venture.create_opportunity(
            "TEST ONLY — evidence-gate exercise",
            "Unverified test hypothesis: some small service operators may lose "
            "work when quote follow-up is inconsistent.",
            "Test persona only — not a real buyer",
            "Disposable test environment only",
        )

        # Register the real HTTP routes/providers, but deliberately do not start
        # the background scheduler. The fresh database keeps the emergency stop ON.
        handler = make_handler(manager)
        controls = store.agency_controls()
        if controls.get("emergency_stop") != 1:
            raise RuntimeError("Safe test must start with the emergency stop enabled")

        server = ArchitectHTTPServer((args.host, args.port), handler)
        actual_port = server.server_address[1]
        print("\nTHE ARCHITECT — SAFE INTERACTIVE TEST")
        print("-------------------------------------")
        print(f"Dashboard:     http://127.0.0.1:{actual_port}/")
        if args.token_file:
            token_path = Path(args.token_file).expanduser().resolve()
            token_path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as token_stream:
                token_stream.write(owner_token)
            print(f"Owner token:   written to {token_path} (permissions 0600)")
        else:
            print(f"Owner token:   {owner_token}")
        print(f"Test project:  {project['id']} (13-role planning workspace)")
        print(f"Test lead:     {opportunity['id']} (no evidence; must remain unqualified)")
        print("Model:         OFFLINE fallback only")
        print("Scheduler:     DISABLED")
        print("External work: BLOCKED — emergency stop is ON")
        print("Storage:       TEMPORARY — deleted when this process exits")
        print("\nPaste the owner token into the dashboard's Owner connection panel.")
        print("Stop the test with Ctrl+C. Do not expose this server publicly.")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping safe test environment…")
        finally:
            server.server_close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
