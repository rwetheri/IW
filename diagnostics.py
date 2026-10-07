"""Optional command-line check that the AI Sandbox key and model work."""
import argparse
import os


def run_cli(call_sandbox, api_error):
    parser = argparse.ArgumentParser(description="Wayfinder server diagnostics")
    parser.add_argument("--check-model", action="store_true",
                        help="send one small text request to the configured AI Sandbox model")
    args = parser.parse_args()
    if args.check_model:
        print("Checking model:", os.environ.get("SANDBOX_MODEL", "gpt-4o"))
        try:
            request_body = {"messages": [{"role": "user", "content": "Reply with OK."}], "max_tokens": 20}
            call_sandbox(request_body, diagnostic=True)
            print("Success: the AI Sandbox accepted a text request. Photo support has not been tested.")
        except api_error as exc:
            print(exc.message)
    else:
        parser.print_help()
