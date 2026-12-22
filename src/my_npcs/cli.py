"""Command-line interface for launching NPCs, the Stage Hub, and checking LLM connectivity."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import subprocess
import sys
from pathlib import Path

import uvicorn

from my_npcs.config import AppSettings
from my_npcs.llm.openai_compat import OpenAICompatClient
from my_npcs.npc.app import create_npc_app
from my_npcs.profiles import ProfileError, load_all_profiles, load_profile
from my_npcs.stage.app import create_stage_app

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="my-npcs",
        description="Digital Circus AI NPC launcher and Stage Hub.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    launch_parser = subparsers.add_parser(
        "launch",
        help="Spawn every NPC profile as its own FastAPI process and run the Stage Hub.",
    )
    launch_parser.add_argument(
        "--profiles-dir",
        type=Path,
        default=None,
        help="Directory of NPC YAML profiles (defaults to PROFILES_DIR).",
    )
    launch_parser.add_argument(
        "--host",
        default=None,
        help="Stage Hub host (defaults to STAGE_HOST).",
    )
    launch_parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Stage Hub port (defaults to STAGE_PORT).",
    )

    npc_parser = subparsers.add_parser(
        "npc",
        help="Run a single NPC FastAPI process from a YAML profile or profile folder.",
    )
    npc_parser.add_argument(
        "profile_path",
        type=Path,
        help=(
            "Path to the NPC profile folder or YAML file "
            "(e.g., profiles/pomni or profiles/pomni/profile.yaml)."
        ),
    )

    stage_parser = subparsers.add_parser(
        "stage",
        help="Run only the Stage Hub FastAPI server.",
    )
    stage_parser.add_argument(
        "--profiles-dir",
        type=Path,
        default=None,
        help="Directory of NPC YAML profiles (defaults to PROFILES_DIR).",
    )
    stage_parser.add_argument(
        "--host",
        default=None,
        help="Stage Hub host (defaults to STAGE_HOST).",
    )
    stage_parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Stage Hub port (defaults to STAGE_PORT).",
    )

    subparsers.add_parser(
        "check-llm",
        help="Probe the configured OpenAI-compatible LLM server and print diagnostics.",
    )

    return parser


def _cmd_npc(profile_path: Path, settings: AppSettings) -> int:
    profile = load_profile(profile_path)
    app = create_npc_app(profile=profile, settings=settings)
    print(
        f"Starting {profile.avatar_emoji} {profile.name} ({profile.id}) "
        f"on http://{profile.host}:{profile.port} [provider={settings.llm_provider}]",
        flush=True,
    )
    uvicorn.run(app, host=profile.host, port=profile.port, log_level="info")
    return 0


def _cmd_stage(
    *,
    profiles_dir: Path,
    host: str,
    port: int,
    settings: AppSettings,
) -> int:
    profiles = load_all_profiles(profiles_dir)
    app = create_stage_app(profiles=profiles, settings=settings)
    tts = app.state.orchestrator.get_tts_status()
    tts_label = f"{tts['provider']} ({tts['model']})" if tts["enabled"] else "off"
    print(
        f"Starting 🎪 Digital Circus Stage Hub on http://{host}:{port} "
        f"({len(profiles)} NPCs configured, provider={settings.llm_provider}, tts={tts_label})",
        flush=True,
    )
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def _terminate_children(children: list[subprocess.Popen[bytes]]) -> None:
    for proc in children:
        if proc.poll() is None:
            proc.terminate()
    for proc in children:
        if proc.poll() is None:
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)


def _cmd_launch(
    *,
    profiles_dir: Path,
    host: str,
    port: int,
    settings: AppSettings,
) -> int:
    profiles = load_all_profiles(profiles_dir)
    children: list[subprocess.Popen[bytes]] = []

    def _handle_signal(signum: int, _frame: object) -> None:
        print(f"\nReceived signal {signum}; shutting down Digital Circus...", flush=True)
        _terminate_children(children)
        raise SystemExit(0)

    previous_sigterm = signal.signal(signal.SIGTERM, _handle_signal)

    try:
        for profile in profiles:
            if profile.source_path is None:
                raise ProfileError(f"Profile '{profile.id}' is missing a source_path.")
            proc = subprocess.Popen(
                [sys.executable, "-m", "my_npcs", "npc", str(profile.source_path)],
            )
            children.append(proc)

        app = create_stage_app(profiles=profiles, settings=settings)
        tts = app.state.orchestrator.get_tts_status()
        tts_label = f"{tts['provider']} ({tts['model']})" if tts["enabled"] else "off"

        print("\n🎪 Digital Circus is launching!", flush=True)
        for profile in profiles:
            print(
                f"  • {profile.avatar_emoji} {profile.name}: {profile.url}",
                flush=True,
            )
        print(f"  • 🎭 Stage Hub UI: http://{host}:{port}", flush=True)
        print(f"  • 🔊 TTS Audio   : {tts_label}\n", flush=True)

        uvicorn.run(app, host=host, port=port, log_level="info")
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
        _terminate_children(children)


async def _run_check_llm(settings: AppSettings) -> int:
    client = OpenAICompatClient(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
    try:
        result = await client.check_connection()
    finally:
        await client.aclose()

    print("=== my-npcs LLM Connectivity Check ===")
    print(f"Configured provider : {settings.llm_provider}")
    print(f"LLM_BASE_URL        : {result['base_url']}")
    print(f"LLM_MODEL           : {result['configured_model']}")
    print(f"/models HTTP status : {result['models_status']}")
    models = result.get("available_models") or []
    print(f"Available models    : {', '.join(models) if models else '(none listed)'}")

    if result["ok"]:
        print(f"Resolved model      : {result.get('resolved_model')}")
        print(f"Latency             : {result.get('latency_ms')} ms")
        print(f"Sample reply        : {result.get('sample_reply')}")
        print("Status              : OK — ready for LLM_PROVIDER=openai_compat!")
        return 0

    print(f"Status              : FAILED — {result['error']}")
    print(
        "\nTroubleshooting:\n"
        "  1. Verify your mlx_lm / OpenAI-compatible server is running and bound to 0.0.0.0.\n"
        "  2. Confirm LLM_BASE_URL in .env ends with /v1 (e.g., http://192.168.1.50:8080/v1).\n"
        "  3. If /models listed a model ID, copy it into LLM_MODEL in .env."
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    """Entry point for `python -m my_npcs` and the `my-npcs` console script."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    settings = AppSettings()

    try:
        if args.command == "npc":
            return _cmd_npc(args.profile_path, settings)

        if args.command == "stage":
            return _cmd_stage(
                profiles_dir=args.profiles_dir or settings.profiles_dir,
                host=args.host or settings.stage_host,
                port=args.port or settings.stage_port,
                settings=settings,
            )

        if args.command == "launch":
            return _cmd_launch(
                profiles_dir=args.profiles_dir or settings.profiles_dir,
                host=args.host or settings.stage_host,
                port=args.port or settings.stage_port,
                settings=settings,
            )

        if args.command == "check-llm":
            return asyncio.run(_run_check_llm(settings))
    except ProfileError as exc:
        print(f"Profile error: {exc}", file=sys.stderr)
        return 2

    return 1
