"""Set up a content-pinned, independent local validation environment. Never activate production versions."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

from browser_first_step import DEV, ROOT, add_model_option, fingerprint, validation_settings

sys.path.insert(0, str(ROOT))
from s4_task_agent.evolution_store import EvolutionStore


def prepare():
    files = fingerprint(ROOT / "shadow_interface")
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    store = EvolutionStore(DEV / "stores" / digest, ROOT / "shadow_interface")
    store.initialize()
    version = store.active()
    with tempfile.TemporaryDirectory(dir=DEV) as temp:
        store.stage(version["id"], temp)
        if files != fingerprint(Path(temp) / "shadow_interface"):
            raise RuntimeError("The validation store is no longer pinned to the workspace. Select its seed.")
    return store, version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_model_option(parser)
    parser.add_argument("--port", default=8876, type=int)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--login-host", action="append", default=[])
    parser.add_argument("--login-timeout", type=int, default=300)
    parser.add_argument("--token-env")
    args = parser.parse_args()
    settings = validation_settings(parser, args.configured)
    store, version = prepare()
    print("Pinned", version["id"], version["commit"], store.root, flush=True)
    if not args.serve:
        return
    from s4_task_agent import api
    profile = "configured" if args.configured else "interactive"
    sys.argv = [sys.argv[0], "--port", str(args.port), "--evolution-root", str(store.root),
                "--run-root", str(DEV/profile/"runs"), "--profile-dir", str(DEV/profile/"chrome"),
                "--login-timeout", str(args.login_timeout)]
    for host in args.login_host:
        sys.argv.extend(["--login-host", host])
    if args.token_env:
        sys.argv.extend(["--token-env", args.token_env])
    for key in ("provider", "base_url", "model", "api_key_env", "context_window", "max_output_tokens", "thinking",
                "timeout", "browser_channel"):
        sys.argv.extend(["--" + key.replace("_", "-"), str(settings[key])])
    return api.main()


if __name__ == "__main__":
    raise SystemExit(main())
