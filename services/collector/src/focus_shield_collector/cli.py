from __future__ import annotations

import argparse
import dataclasses
import json
import signal
import sys
from pathlib import Path
from typing import Any

from focus_shield_collector.categorizer import ActivityCategorizer
from focus_shield_collector.config import (
    DEFAULT_CONFIG_PATH,
    CollectorConfig,
    TransportMode,
    load_config,
    write_config,
)
from focus_shield_collector.ios_biome import inspect_biome_remote_dir
from focus_shield_collector.ios_knowledge import (
    inspect_knowledge_db,
    lookup_single_syncpeer_ios_model,
)
from focus_shield_collector.launchd import (
    DEFAULT_APP_BUNDLE_PATH,
    install_launchd_agent,
    uninstall_launchd_agent,
)
from focus_shield_collector.logging import configure_logging
from focus_shield_collector.runner import CollectorRunner
from focus_shield_collector.spool import SQLiteSpool


def _write_json_stdout(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="focus-shield-collector",
        description="FocusShield macOS Edge Collector & Chrome Loopback Hub",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Create ~/.focus-shield/config.toml (mode 0600)")
    p_init.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    p_init.add_argument("--ingest-url", default="http://localhost:8000/v1/ingest/events")
    p_init.add_argument("--ingest-api-key", default="focus-shield-ingest-dev-key")
    p_init.add_argument("--s3-bucket", default="")
    p_init.add_argument("--aws-region", default="ap-southeast-2")
    p_init.add_argument(
        "--transport-mode",
        choices=[m.value for m in TransportMode],
        default=TransportMode.HYBRID.value,
    )
    p_init.add_argument("--force", action="store_true", help="Overwrite existing config file")

    p_run = sub.add_parser("run", help="Run the foreground macOS collector + loopback HTTP hub")
    p_run.add_argument("--config", type=Path, default=None)
    p_run.add_argument("--no-loopback", action="store_true")

    p_flush = sub.add_parser("flush", help="Manually drain pending SQLite WAL spool events")
    p_flush.add_argument("--config", type=Path, default=None)
    p_flush.add_argument(
        "--force-s3",
        action="store_true",
        help="Immediately fall back to S3 Cold Path if HTTP ingest is unreachable",
    )

    p_status = sub.add_parser("status", help="Show collector config and SQLite spool status")
    p_status.add_argument("--config", type=Path, default=None)

    p_install = sub.add_parser(
        "install-launchd",
        help="Install and start ~/Library/LaunchAgents/com.focusshield.collector.plist",
    )
    p_install.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    p_install.add_argument(
        "--app-bundle",
        action="store_true",
        help=(
            "Build & ad-hoc sign ~/Applications/FocusShieldCollector.app so macOS Full Disk "
            "Access can be scoped strictly to FocusShield (not general Python or Terminal)"
        ),
    )
    p_install.add_argument("--app-path", type=Path, default=DEFAULT_APP_BUNDLE_PATH)
    p_install.add_argument("--no-load", action="store_true")

    sub.add_parser(
        "uninstall-launchd",
        help="Unload and remove ~/Library/LaunchAgents/com.focusshield.collector.plist",
    )

    p_ios_check = sub.add_parser(
        "ios-check",
        help="Inspect macOS knowledgeC.db & Biome App.InFocus for synced iPhone Screen Time",
    )
    p_ios_check.add_argument("--config", type=Path, default=None)
    p_ios_check.add_argument("--db-path", type=Path, default=None)
    p_ios_check.add_argument("--biome-dir", type=Path, default=None)

    p_ios_sync = sub.add_parser(
        "ios-sync",
        help="Sync iPhone Screen Time intervals from macOS knowledgeC.db & Biome into the spool",
    )
    p_ios_sync.add_argument("--config", type=Path, default=None)
    p_ios_sync.add_argument("--db-path", type=Path, default=None)
    p_ios_sync.add_argument("--biome-dir", type=Path, default=None)
    p_ios_sync.add_argument(
        "--days",
        type=int,
        default=None,
        help="Optional lookback window in days for historical backfill (e.g. --days 7)",
    )
    p_ios_sync.add_argument(
        "--reset-watermark",
        action="store_true",
        help="Ignore saved incremental watermark and re-scan knowledgeC.db (idempotent)",
    )
    p_ios_sync.add_argument(
        "--flush",
        action="store_true",
        help="Immediately flush spooled events upstream after syncing",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logger = configure_logging()

    if args.command == "init":
        target: Path = args.config
        if target.exists() and not args.force:
            cfg = load_config(target)
            _write_json_stdout(
                {
                    "status": "exists",
                    "config_path": str(target),
                    "local_endpoint": f"http://{cfg.local_host}:{cfg.local_port}",
                    "local_token": cfg.local_token,
                }
            )
            return 0
        cfg = CollectorConfig(
            ingest_url=args.ingest_url,
            ingest_api_key=args.ingest_api_key,
            s3_bucket=args.s3_bucket,
            aws_region=args.aws_region,
            transport_mode=TransportMode(args.transport_mode),
        )
        saved = write_config(cfg, target)
        logger.info("collector_config_initialized", config_path=str(saved))
        _write_json_stdout(
            {
                "status": "created",
                "config_path": str(saved),
                "device_id": cfg.device_id,
                "local_endpoint": f"http://{cfg.local_host}:{cfg.local_port}",
                "local_token": cfg.local_token,
            }
        )
        return 0

    if args.command == "status":
        cfg = load_config(args.config)
        spool = SQLiteSpool(Path(cfg.spool_path))
        try:
            stats = spool.stats()
        finally:
            spool.close()
        _write_json_stdout(
            {
                "device_id": cfg.device_id,
                "device_name": cfg.device_name,
                "transport_mode": cfg.transport_mode.value,
                "ingest_url": cfg.ingest_url,
                "s3_bucket": cfg.s3_bucket,
                "local_endpoint": f"http://{cfg.local_host}:{cfg.local_port}",
                "spool_path": cfg.spool_path,
                "pending_events": stats.pending_count,
                "acked_events": stats.acked_count,
                "oldest_pending_age_sec": stats.oldest_pending_age_sec,
            }
        )
        return 0

    if args.command == "flush":
        cfg = load_config(args.config)
        runner = CollectorRunner(config=cfg, logger=logger, enable_loopback=False)
        total_delivered = 0
        last_transport = ""
        try:
            while True:
                result = runner.flush_spool_once(
                    ignore_backoff=True,
                    force_s3_fallback=bool(args.force_s3),
                )
                if result is None:
                    break
                total_delivered += result.delivered_count
                last_transport = result.transport
        finally:
            runner._spool.close()
        _write_json_stdout(
            {
                "status": "ok",
                "delivered_count": total_delivered,
                "transport": last_transport,
            }
        )
        return 0

    if args.command == "install-launchd":
        cfg_path: Path = args.config
        if not cfg_path.exists():
            write_config(CollectorConfig(), cfg_path)
        plist = install_launchd_agent(
            config_path=cfg_path,
            load_now=not args.no_load,
            use_app_bundle=bool(args.app_bundle),
            app_path=args.app_path,
        )
        logger.info(
            "launchd_agent_installed",
            plist_path=str(plist),
            app_bundle=str(args.app_path) if args.app_bundle else "",
        )
        out: dict[str, Any] = {"status": "installed", "plist_path": str(plist)}
        if args.app_bundle:
            out["app_bundle_path"] = str(args.app_path)
        _write_json_stdout(out)
        return 0

    if args.command == "uninstall-launchd":
        removed = uninstall_launchd_agent()
        logger.info("launchd_agent_uninstalled", removed=removed)
        _write_json_stdout({"status": "removed" if removed else "not_found"})
        return 0

    if args.command == "ios-check":
        cfg = load_config(args.config)
        resolved_db = args.db_path or Path(cfg.ios_knowledge_db_path).expanduser()
        resolved_biome = args.biome_dir or Path(cfg.ios_biome_remote_dir).expanduser()
        cat = ActivityCategorizer(
            app_overrides=cfg.app_category_overrides,
            domain_overrides=cfg.domain_category_overrides,
        )
        diag = inspect_knowledge_db(
            db_path=resolved_db,
            categorizer=cat,
            device_name_overrides=cfg.ios_device_name_overrides,
            bundle_overrides=cfg.ios_bundle_overrides,
        )
        fallback_model = lookup_single_syncpeer_ios_model(resolved_db)
        biome_diag = inspect_biome_remote_dir(
            biome_dir=resolved_biome,
            categorizer=cat,
            device_name_overrides=cfg.ios_device_name_overrides,
            bundle_overrides=cfg.ios_bundle_overrides,
            fallback_ios_model=fallback_model,
        )
        payload = dataclasses.asdict(diag)
        payload["biome"] = dataclasses.asdict(biome_diag)
        _write_json_stdout(payload)
        return 0 if (diag.readable or biome_diag.readable) else 1

    if args.command == "ios-sync":
        cfg = load_config(args.config)
        runner = CollectorRunner(config=cfg, logger=logger, enable_loopback=False)
        try:
            sync_summary = runner.sync_ios_once(
                db_path=args.db_path,
                biome_dir=args.biome_dir,
                since_days=args.days,
                reset_watermark=bool(args.reset_watermark),
            )
            delivered = 0
            transport = ""
            if args.flush and sync_summary.get("status") == "ok":
                while True:
                    res = runner.flush_spool_once(ignore_backoff=True)
                    if res is None:
                        break
                    delivered += res.delivered_count
                    transport = res.transport
            sync_summary["flushed_count"] = delivered
            sync_summary["flush_transport"] = transport
        finally:
            runner._spool.close()
        _write_json_stdout(sync_summary)
        return 0 if sync_summary.get("status") == "ok" else 1

    if args.command == "run":
        cfg = load_config(args.config)
        runner = CollectorRunner(
            config=cfg,
            logger=logger,
            enable_loopback=not bool(args.no_loopback),
        )

        def _handle_sig(_signum: int, _frame: Any) -> None:
            runner.stop()

        signal.signal(signal.SIGINT, _handle_sig)
        signal.signal(signal.SIGTERM, _handle_sig)
        runner.run_forever()
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
