"""Command line: `python -m approvals migrate | serve | recover`."""
import argparse


def main() -> None:
    parser = argparse.ArgumentParser(prog="approvals")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the tables")
    commands.add_parser("recover", help="finish approvals whose server died partway")
    serve = commands.add_parser("serve", help="run one copy of the API")
    serve.add_argument("--port", type=int, default=8000)
    options = parser.parse_args()

    if options.command == "migrate":
        from approvals.db import migrate

        migrate()
    elif options.command == "recover":
        from approvals.service import recover

        print("finished:", recover())
    else:
        import uvicorn

        uvicorn.run("approvals.api:app", host="127.0.0.1", port=options.port, log_level="warning")


if __name__ == "__main__":
    main()
