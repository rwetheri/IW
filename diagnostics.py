"""Developer commands: check model access and report token usage."""
import argparse

import usage
from sandbox import configured_model, challenger_model


def run_cli(call_sandbox, api_error):
    parser = argparse.ArgumentParser(description="Wayfinder server diagnostics")
    parser.add_argument("--check-model", nargs="?", const="", metavar="MODEL",
                        help="send one small text request; defaults to SANDBOX_MODEL")
    parser.add_argument("--check-challenger", action="store_true",
                        help="check the model behind the Challenge button (CHALLENGER_MODEL)")
    parser.add_argument("--usage", nargs="?", const="", metavar="YYYY-MM",
                        help="print token usage for this month, or for the given month")
    args = parser.parse_args()
    if args.usage is not None:
        usage.print_report(args.usage or None)
    elif args.check_model is not None or args.check_challenger:
        model = challenger_model() if args.check_challenger else (args.check_model or configured_model())
        print("Checking model:", model)
        try:
            request_body = {"messages": [{"role": "user", "content": "Reply with OK."}], "max_tokens": 20}
            call_sandbox(request_body, diagnostic=True, model=model, purpose="check")
            print("Success: the AI Sandbox accepted a text request. Photo support has not been tested.")
        except api_error as exc:
            print(exc.message)
    else:
        parser.print_help()
