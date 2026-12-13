"""Application entry point for the Smart Social Media Scheduler & Analytics System."""

from __future__ import annotations

import argparse

from src.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Smart Social Media Scheduler & Analytics System"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    args = parser.parse_args()

    server, ctx = create_server(host=args.host, port=args.port, seed_demo=True)
    ctx.scheduler.start()
    print(f"Smart Social Media Scheduler running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down scheduler and HTTP server...")
    finally:
        ctx.scheduler.stop()
        server.server_close()
#nmkhbvvjsefjw3lrk;pwlew'wlwe'ewl'erw;f

if __name__ == "__main__":
    print("started")
    main()
   

