"""命令行入口：初始化、入库、导入预订、参数估计、推荐、离线验收。

HTTP 服务是后续入站适配器；它应复用这里调用的 application 服务，而不是
另起一套业务逻辑。
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import replace
from typing import Any, Sequence

from staybalance.adapters.csv_io import read_bookings_file
from staybalance.adapters.payloads import (
    alpha_drift_payload,
    catalog_payload,
    comparison_payload,
    estimation_payload,
    evaluation_payload,
    ingest_payload,
    recommend_payload,
    residual_payload,
)
from staybalance.application.acceptance import alpha_drift_report
from staybalance.application.residual import (
    ResidualTrainingConfig,
    ResidualTrainer,
)
from staybalance.bootstrap import build_app
from staybalance.config import load_settings
from staybalance.timeutil import parse_iso


def _json_dump(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None, help="SQLite 路径，覆盖 STAYBALANCE_DB")

    parser = argparse.ArgumentParser(prog="staybalance", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", parents=[common], help="创建数据库与表")
    subparsers.add_parser("catalog", parents=[common], help="打印目的地统计与类型")
    serve = subparsers.add_parser(
        "serve", parents=[common], help="启动 HTTP API 与 Web 控制台"
    )
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)
    serve.add_argument("--settings-file", default=None)

    estimate = subparsers.add_parser(
        "estimate", parents=[common], help="估计群体先验与用户参数"
    )
    estimate.add_argument("--cutoff", required=True, help="ISO 时间；只用此前预订")
    estimate.add_argument(
        "--keep-existing",
        action="store_true",
        help="保留已有参数/先验；默认按当前 cutoff 全量重建",
    )
    estimate.add_argument(
        "--features",
        default=None,
        help="逗号分隔的估计维度；默认使用 STAYBALANCE_ESTIMATOR_FEATURES",
    )

    ingest = subparsers.add_parser("ingest", parents=[common], help="分页入库酒店")
    ingest.add_argument("--destination", required=True)
    ingest.add_argument("--price-min", type=float, default=None)
    ingest.add_argument("--price-max", type=float, default=None)
    ingest.add_argument("--stars", default="", help="例如 3,4")
    ingest.add_argument("--since", default=None, help="ISO 时间，增量抓取")
    ingest.add_argument("--page-size", type=int, default=None)
    ingest.add_argument("--max-pages", type=int, default=None)
    ingest.add_argument("--max-hotels", type=int, default=None)
    ingest.add_argument("--no-resume", action="store_true")
    ingest.add_argument("--provider-file", default=None, help="local_json 数据文件")

    import_bookings = subparsers.add_parser(
        "import-bookings", parents=[common], help="导入预订 CSV"
    )
    import_bookings.add_argument("path")

    recommend = subparsers.add_parser("recommend", parents=[common], help="生成推荐")
    recommend.add_argument("--user", required=True)
    recommend.add_argument("--destination", required=True)
    recommend.add_argument("--k", type=int, default=10)

    evaluate = subparsers.add_parser("evaluate", parents=[common], help="时间切分离线验收")
    evaluate.add_argument("--cutoff", required=True, help="ISO 时间")
    evaluate.add_argument("--k", type=int, default=10)
    evaluate.add_argument(
        "--no-estimate",
        action="store_true",
        help="使用现有参数；默认先用 cutoff 前历史重新估计，避免泄漏",
    )

    acceptance = subparsers.add_parser(
        "acceptance",
        parents=[common],
        help="个性化 vs 群体先验基线，并输出 α 漂移诊断",
    )
    acceptance.add_argument("--cutoff", required=True, help="ISO 时间")
    acceptance.add_argument("--k", type=int, default=10)
    acceptance.add_argument(
        "--no-estimate",
        action="store_true",
        help="使用现有参数；默认先用 cutoff 前历史重新估计，避免泄漏",
    )

    train_residual = subparsers.add_parser(
        "train-residual",
        parents=[common],
        help="用 PU 负采样训练浅层残差精排模型",
    )
    train_residual.add_argument("--cutoff", required=True, help="ISO 时间")
    train_residual.add_argument("--output", required=True, help="模型 JSON 输出路径")
    train_residual.add_argument(
        "--no-estimate",
        action="store_true",
        help="使用现有参数；默认先用 cutoff 前历史重新估计",
    )
    train_residual.add_argument("--negatives", type=int, default=4)
    train_residual.add_argument("--hidden", type=int, default=8)
    train_residual.add_argument("--epochs", type=int, default=100)
    train_residual.add_argument("--learning-rate", type=float, default=0.05)
    train_residual.add_argument("--seed", type=int, default=42)
    train_residual.add_argument(
        "--features",
        default=None,
        help="逗号分隔的残差输入维度；默认使用 STAYBALANCE_ESTIMATOR_FEATURES",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "serve":
        if args.db:
            os.environ["STAYBALANCE_DB_PATH"] = args.db
        from staybalance.adapters.web.server import run_server

        try:
            run_server(
                settings_file=args.settings_file,
                host=args.host,
                port=args.port,
            )
        except (ValueError, OSError) as exc:
            print(f"error: {exc}")
            return 2
        return 0

    try:
        settings = load_settings()
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}")
        return 2
    if args.db:
        settings = replace(settings, db_path=args.db)

    try:
        if args.command == "init":
            app = build_app(settings, with_provider=False)
            print(f"initialized storage={settings.storage} db={settings.db_path}")
            print(f"hotels={app.store.hotel_count()} bookings={app.store.booking_count()}")
            return 0

        if args.command == "ingest":
            if args.provider_file:
                settings = replace(
                    settings, provider="local_json", provider_local_path=args.provider_file
                )
            app = build_app(settings)
            assert app.ingestion is not None
            stars = tuple(int(part) for part in args.stars.split(",") if part.strip())
            report = app.ingestion.ingest(
                args.destination,
                price_min=args.price_min,
                price_max=args.price_max,
                stars=stars,
                updated_since=parse_iso(args.since) if args.since else None,
                resume=not args.no_resume,
                max_pages=args.max_pages,
                max_hotels=args.max_hotels,
            )
            _json_dump(ingest_payload(report))
            return 0

        if args.command == "import-bookings":
            app = build_app(settings, with_provider=False)
            bookings = read_bookings_file(args.path)
            inserted = app.store.upsert_bookings(bookings)
            print(f"imported bookings={inserted} total={app.store.booking_count()}")
            return 0

        if args.command == "catalog":
            app = build_app(settings, with_provider=False)
            _json_dump(catalog_payload(app))
            return 0

        if args.command == "estimate":
            if args.features is not None:
                settings = replace(
                    settings,
                    estimator_features=tuple(
                        part.strip()
                        for part in args.features.split(",")
                        if part.strip()
                    ),
                )
            app = build_app(settings, with_provider=False)
            report = app.estimator.run(
                parse_iso(args.cutoff), replace=not args.keep_existing
            )
            _json_dump(estimation_payload(report))
            return 0

        if args.command == "recommend":
            app = build_app(settings, with_provider=False)
            result = app.recommender.recommend(
                args.user, args.destination, app.catalog, k=args.k
            )
            _json_dump(recommend_payload(app, result))
            return 0

        if args.command == "evaluate":
            app = build_app(settings, with_provider=False)
            cutoff = parse_iso(args.cutoff)
            if args.no_estimate:
                extra_notes = (
                    "using existing parameters; caller must ensure pre-cutoff history",
                )
            else:
                app.estimator.run(cutoff, replace=True)
                extra_notes = ("parameters re-estimated from pre-cutoff history",)
            report = app.evaluator.run(cutoff, k=args.k, extra_notes=extra_notes)
            _json_dump(evaluation_payload(report))
            return 0

        if args.command == "acceptance":
            app = build_app(settings, with_provider=False)
            cutoff = parse_iso(args.cutoff)
            if args.no_estimate:
                extra_notes = (
                    "using existing parameters; caller must ensure pre-cutoff history",
                )
            else:
                app.estimator.run(cutoff, replace=True)
                extra_notes = ("parameters re-estimated from pre-cutoff history",)
            comparison = app.evaluator.compare(
                cutoff, k=args.k, extra_notes=extra_notes
            )
            drift = alpha_drift_report(app.store, settings.type_labels)
            _json_dump(
                {
                    "comparison": comparison_payload(comparison),
                    "alpha_drift": alpha_drift_payload(drift),
                }
            )
            return 0

        if args.command == "train-residual":
            if args.features is not None:
                settings = replace(
                    settings,
                    estimator_features=tuple(
                        part.strip()
                        for part in args.features.split(",")
                        if part.strip()
                    ),
                )
            app = build_app(settings, with_provider=False)
            cutoff = parse_iso(args.cutoff)
            if not args.no_estimate:
                app.estimator.run(cutoff, replace=True)
            config = ResidualTrainingConfig(
                feature_names=settings.estimator_features,
                type_labels=settings.type_labels,
                hidden=args.hidden,
                epochs=args.epochs,
                learning_rate=args.learning_rate,
                negatives_per_booking=args.negatives,
                seed=args.seed,
            )
            trainer = ResidualTrainer(
                app.store,
                app.store,
                app.store,
                app.catalog,
                config=config,
            )
            ranker, report = trainer.train(cutoff)
            ranker.save(args.output)
            _json_dump(residual_payload(args.output, report, config))
            return 0

        raise ValueError(f"unknown command: {args.command}")
    except (ValueError, KeyError) as exc:
        print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
