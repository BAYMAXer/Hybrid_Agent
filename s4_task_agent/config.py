"""Resolve task model options shared by the CLI and local HTTP server."""

from urllib.parse import urlsplit

from .prime import (
    LOCAL_BASE_URL,
    LOCAL_CONTEXT_WINDOW,
    LOCAL_MODEL,
    OPENAI_BASE_URL,
    OPENAI_CONTEXT_WINDOW,
    OPENAI_MODEL,
)


MODEL_PROVIDERS = ("compatible", "openai")


def configure_model_args(parser, args, env):
    """Apply environment defaults to parsed CLI arguments and validate the result."""
    if args.provider is None:
        args.provider = env.get("S4_MODEL_PROVIDER") or "compatible"
    if args.provider not in MODEL_PROVIDERS:
        parser.error("Set S4_MODEL_PROVIDER to compatible or openai.")
    use_responses = args.provider == "openai"

    if args.base_url is None:
        default_url = OPENAI_BASE_URL if use_responses else LOCAL_BASE_URL
        args.base_url = env.get("S4_MODEL_BASE_URL") or default_url
    if args.model is None:
        default_model = OPENAI_MODEL if use_responses else LOCAL_MODEL
        args.model = env.get("S4_MODEL_ID") or default_model
    if args.api_key_env is None:
        args.api_key_env = env.get("S4_MODEL_API_KEY_ENV") or None

    args.base_url = args.base_url.rstrip("/")
    invalid_url = "Use an HTTP(S) API base URL without credentials, a query, or a fragment."
    try:
        url = urlsplit(args.base_url)
    except ValueError:
        parser.error(invalid_url)
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.query or url.fragment):
        parser.error(invalid_url)

    if use_responses:
        if url.scheme != "https" and url.hostname not in {"127.0.0.1", "localhost", "::1"}:
            parser.error("OpenAI Responses requires HTTPS except for a loopback test endpoint.")
        if not args.api_key_env:
            if args.base_url != OPENAI_BASE_URL:
                parser.error("Set S4_MODEL_API_KEY_ENV or --api-key-env when overriding the OpenAI base URL.")
            args.api_key_env = "OPENAI_API_KEY"
    if args.api_key_env and not env.get(args.api_key_env):
        parser.error(f"Set {args.api_key_env} in your environment or in the project .env file.")

    if args.context_window is None:
        args.context_window = OPENAI_CONTEXT_WINDOW if use_responses else LOCAL_CONTEXT_WINDOW
    if args.max_output_tokens is None:
        args.max_output_tokens = 4096 if use_responses else 1024
    if args.thinking is None:
        args.thinking = "low" if use_responses else "off"
    if not 0 < args.max_output_tokens < args.context_window or args.timeout <= 0:
        parser.error("Use a positive timeout and 0 < max-output-tokens < context-window.")
