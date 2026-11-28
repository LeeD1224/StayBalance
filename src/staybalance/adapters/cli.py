"""命令行入口：初始化、入库、导入预订、推荐、离线验收。

HTTP 服务是后续入站适配器；它应复用这里调用的 application 服务，而不是
另起一套业务逻辑。
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Sequence

from staybalance.bootstrap import App, build_app
from staybalance.config import Settings
from staybalance.domain.models import Booking
from staybalance.timeutil import parse_iso


def _json_dump(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _parse_bool(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y"}


def _read_bookings(path: str | Path) -> list[Booking]:
    required = {
        "booking_id",
        "user_id",
        "hotel_id",
        "destination_id",
        "price",
        "booked_at",
    }
    bookings: list[Booking] = []
    with Path(path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"bookings CSV is missing columns: {sorted(missing)}")
        for line_number, row in enumerate(reader, start=2):
            try:
                bookings.append(
                    Booking(
                        booking_id=row["booking_id"].strip(),
                        user_id=row["user_id"].strip(),
                        hotel_id=row["hotel_id"].strip(),
                        destination_id=row["destination_id"].strip(),
                        price=float(row["price"]),
                        booked_at=parse_iso(row["booked_at"]),
                        cancelled=_parse_bool(row.get("cancelled")),
                        nights=int(row.get("nights") or 1),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"bookings CSV line {line_number}: {exc}") from exc
    return bookings


def _catalog_payload(app: App) -> list[dict[str, Any]]:
    return [
        {
            "destination_id": destination_id,
            "type": app.catalog.type_by_destination.get(destination_id),
            "hotels": stats.hotel_count,
            "median_price": stats.median_price,
            "chain_ratio": round(stats.chain_ratio, 4),
        }
        for destination_id, stats in app.catalog.stats.items()
    ]


def _recommend_payload(app: App, result: Any) -> dict[str, Any]:
    items = []
    for item in result.items:
        hotel = app.catalog.hotels_by_id.get(item.hotel_id)
        reasons = sorted(
            (
                (name, contribution)
                for name, contribution in item.contributions.items()
                if abs(contribution) > 1e-12
            ),
            key=lambda pair: abs(pair[1]),
            reverse=True,
        )[:3]
        items.append(
            {
                "hotel_id": item.hotel_id,
                "name": hotel.name if hotel else "",
                "price": hotel.price if hotel else None,
                "star": hotel.star if hotel else None,
                "score": round(item.score, 6),
                "price_percentile": round(item.price_percentile, 4),
                "source": item.source,
                "top_reasons": [
                    [name, round(contribution, 6)] for name, contribution in reasons
                ],
            }
        )
    return {
        "user_id": result.user_id,
        "destination_id": result.destination_id,
        "destination_type": result.destination_type,
        "personalized": result.personalized,
        "candidate_count": result.candidate_count,
        "applied_adjusters": list(result.applied_adjusters),
        "items": items,
    }


def _evaluation_payload(report: Any) -> dict[str, Any]:
    return {
        "cutoff": report.cutoff.isoformat(),
        "k": report.k,
        "cases": report.cases,
        "overall_ndcg": round(report.overall_ndcg, 6),
        "overall_hit": round(report.overall_hit, 6),
        "personalized_cases": report.personalized_cases,
        "buckets": [
            {
                **asdict(bucket),
                "ndcg": round(bucket.ndcg, 6),
                "hit": round(bucket.hit, 6),
            }
            for bucket in report.buckets
        ],
        "notes": list(report.notes),
    }


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=None, help="SQLite 路径，覆盖 STAYBALANCE_DB")

    parser = argparse.ArgumentParser(prog="staybalance", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", parents=[common], help="创建数据库与表")
    subparsers.add_parser("catalog", parents=[common], help="打印目的地统计与类型")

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

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = Settings.from_env()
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
            _json_dump(asdict(report))
            return 0

        if args.command == "import-bookings":
            app = build_app(settings, with_provider=False)
            bookings = _read_bookings(args.path)
            inserted = app.store.upsert_bookings(bookings)
            print(f"imported bookings={inserted} total={app.store.booking_count()}")
            return 0

        if args.command == "catalog":
            app = build_app(settings, with_provider=False)
            _json_dump(_catalog_payload(app))
            return 0

        if args.command == "recommend":
            app = build_app(settings, with_provider=False)
            result = app.recommender.recommend(
                args.user, args.destination, app.catalog, k=args.k
            )
            _json_dump(_recommend_payload(app, result))
            return 0

        if args.command == "evaluate":
            app = build_app(settings, with_provider=False)
            report = app.evaluator.run(parse_iso(args.cutoff), k=args.k)
            _json_dump(_evaluation_payload(report))
            return 0

        raise ValueError(f"unknown command: {args.command}")
    except (ValueError, KeyError) as exc:
        print(f"error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
