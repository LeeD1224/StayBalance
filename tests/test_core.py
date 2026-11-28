from __future__ import annotations

import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from staybalance.adapters.providers.http_json import FieldMap, _hotel_from_item
from staybalance.adapters.storage.memory import MemoryStore
from staybalance.adapters.storage.sqlite import SqliteStore
from staybalance.application.acceptance import alpha_drift_report
from staybalance.application.catalog import Catalog
from staybalance.application.evaluation import OfflineEvaluator
from staybalance.application.ingest import HotelIngestionService
from staybalance.application.ports import HotelPage, HotelQuery
from staybalance.application.ranking import LinearWtpRanker
from staybalance.application.recall import AttributeClusterRecall
from staybalance.application.recommend import RecommendationService
from staybalance.application.residual import (
    ResidualRanker,
    ResidualTrainingConfig,
    ResidualTrainer,
    residual_vector,
)
from staybalance.application.updates import PreferenceObservation, PreferenceUpdateService
from staybalance.domain.destination_typing import assign_type_labels, compute_destination_stats
from staybalance.domain.features import FEATURE_NAMES, build_features
from staybalance.domain.metrics import ndcg_at_k, recall_at_k
from staybalance.domain.models import Booking, DestinationStats, Hotel, ecdf
from staybalance.domain.params import (
    ContextParams,
    GroupPrior,
    NormalPosterior,
    has_personal_signal,
    is_informative,
    neutral_prior,
    resolve_alpha,
    resolve_wtp,
)


def hotel(
    hotel_id: str,
    destination_id: str,
    *,
    price: float | None,
    star: float | None,
    rating: float | None,
    brand: str | None = None,
    distance_km: float | None = 1.0,
) -> Hotel:
    return Hotel(
        hotel_id=hotel_id,
        destination_id=destination_id,
        price_min=price,
        price_med=price,
        price_max=price,
        star=star,
        rating=rating,
        brand=brand,
        free_cancellation=True,
        breakfast=True,
        distance_km=distance_km,
    )


def build_recommender(store: MemoryStore) -> RecommendationService:
    return RecommendationService(
        store,
        store,
        AttributeClusterRecall(),
        LinearWtpRanker(),
    )


class DomainTests(unittest.TestCase):
    def test_price_percentile_uses_midrank(self) -> None:
        self.assertAlmostEqual(ecdf((100.0, 200.0), 100.0), 0.25)
        self.assertAlmostEqual(ecdf((100.0, 200.0), 150.0), 0.5)
        self.assertAlmostEqual(ecdf((100.0, 200.0), 200.0), 0.75)
        self.assertEqual(ecdf((), 42.0), 0.5)

    def test_destination_types_are_stable_under_fixed_cutoffs(self) -> None:
        stats = {
            "a": DestinationStats("a", median_price=90.0),
            "b": DestinationStats("b", median_price=200.0),
            "c": DestinationStats("c", median_price=400.0),
            "d": DestinationStats("d", median_price=None),
        }
        labels = assign_type_labels(stats, cutoffs=(150.0, 300.0))
        self.assertEqual(labels["a"], "tier_low")
        self.assertEqual(labels["b"], "tier_mid")
        self.assertEqual(labels["c"], "tier_high")
        self.assertEqual(labels["d"], "tier_unknown")

    def test_features_discretize_within_destination(self) -> None:
        hotels = [
            hotel("h1", "d", price=100, star=3, rating=7.0, distance_km=0.5),
            hotel("h2", "d", price=150, star=4, rating=8.0, distance_km=1.0),
            hotel("h3", "d", price=400, star=5, rating=9.0, distance_km=4.0),
        ]
        stats = compute_destination_stats(hotels)["d"]
        features = build_features(hotels[2], stats)
        self.assertEqual(features["star_5"], 1.0)
        self.assertEqual(features["rating_top_quartile"], 1.0)
        self.assertEqual(features["distance_far"], 1.0)
        self.assertEqual(features["chain_brand"], 0.0)

    def test_normal_posterior_updates(self) -> None:
        prior = NormalPosterior(mean=0.0, var=1.0)
        posterior = prior.observe(1.0, 1.0)
        self.assertAlmostEqual(posterior.mean, 0.5)
        self.assertAlmostEqual(posterior.var, 0.5)
        many = prior.observe_many([1.0, 1.0], 1.0)
        self.assertAlmostEqual(many.mean, 2.0 / 3.0)

    def test_informative_threshold(self) -> None:
        prior = NormalPosterior(mean=0.0, var=1.0)
        self.assertTrue(is_informative(prior, NormalPosterior(0.1, 0.5)))
        self.assertFalse(is_informative(prior, NormalPosterior(0.1, 0.95)))
        self.assertFalse(is_informative(prior, None))

    def test_ndcg_and_recall(self) -> None:
        self.assertAlmostEqual(
            ndcg_at_k(["a", "b", "c"], {"b": 1.0}, k=10), 1.0 / 1.584962500721156
        )
        self.assertEqual(recall_at_k(["a", "b"], {"b"}, k=2), 1.0)
        self.assertEqual(recall_at_k(["a"], {"b"}, k=10), 0.0)


class ProviderTests(unittest.TestCase):
    def test_price_trio_prefers_explicit_and_falls_back_once(self) -> None:
        fm = FieldMap()
        explicit = _hotel_from_item(
            {
                "hotel_id": "h1",
                "price_min": 80,
                "price_med": 100,
                "price_max": 130,
                "price": 999,
            },
            fm,
            "d",
        )
        self.assertEqual(
            (explicit.price_min, explicit.price_med, explicit.price_max),
            (80.0, 100.0, 130.0),
        )

        fallback = _hotel_from_item({"hotel_id": "h2", "price": "99.5"}, fm, "d")
        self.assertEqual(
            (fallback.price_min, fallback.price_med, fallback.price_max),
            (99.5, 99.5, 99.5),
        )

        incomplete = _hotel_from_item(
            {"hotel_id": "h3", "price_min": 80, "price_med": 100}, fm, "d"
        )
        self.assertEqual(
            (incomplete.price_min, incomplete.price_med, incomplete.price_max),
            (None, None, None),
        )

    def test_unknown_boolean_stays_unknown(self) -> None:
        hotel = _hotel_from_item(
            {
                "hotel_id": "h1",
                "free_cancellation": "mystery",
                "breakfast": "false",
            },
            FieldMap(),
            "d",
        )
        self.assertIsNone(hotel.free_cancellation)
        self.assertIs(hotel.breakfast, False)


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore()
        self.hotels = [
            hotel("h1", "d1", price=100.0, star=3.0, rating=8.0),
            hotel("h2", "d1", price=200.0, star=4.0, rating=8.5, brand="Chain"),
        ]
        self.store.upsert_hotels(self.hotels)
        self.catalog = Catalog.build(
            self.hotels, cutoffs=(150.0,), labels=("low", "high")
        )
        self.recommender = build_recommender(self.store)

    def test_cold_start_uses_group_prior(self) -> None:
        result = self.recommender.recommend("u1", "d1", self.catalog, k=10)
        self.assertFalse(result.personalized)
        self.assertEqual(result.items[0].hotel_id, "h1")

    def test_personalized_params_drive_ranking(self) -> None:
        prior = neutral_prior("high")
        params = ContextParams(
            user_id="u1",
            destination_type="high",
            wtp={"star_4": NormalPosterior(mean=1.0, var=0.01)},
            alpha=NormalPosterior(mean=0.0, var=0.01),
            cluster_freq={},
        )
        self.assertTrue(has_personal_signal(params, prior))
        self.store.put_params(params)

        result = self.recommender.recommend("u1", "d1", self.catalog, k=10)
        self.assertTrue(result.personalized)
        self.assertEqual(result.items[0].hotel_id, "h2")

    def test_preference_update_persists_posterior_and_cluster(self) -> None:
        service = PreferenceUpdateService(self.store, self.store)
        updated = service.apply(
            PreferenceObservation(
                user_id="u1",
                destination_type="high",
                wtp={"star_4": 1.0},
                wtp_noise_var=0.1,
                alpha=0.0,
                alpha_noise_var=0.1,
                cluster_signature="star_4|chain_brand",
            )
        )
        self.assertAlmostEqual(updated.wtp["star_4"].var, 1.0 / 14.0)
        self.assertEqual(updated.cluster_freq["star_4|chain_brand"], 1)
        stored = self.store.get_params("u1", "high")
        assert stored is not None
        self.assertAlmostEqual(stored.alpha.mean, (0.3 * 4.0) / 14.0)

    def test_ingest_is_paginated_and_checkpointed(self) -> None:
        class FakeProvider:
            def __init__(self) -> None:
                self.calls = 0

            def fetch(self, query: HotelQuery) -> HotelPage:
                self.calls += 1
                if query.cursor is None:
                    return HotelPage(
                        hotels=(Hotel("a", "d"),), next_cursor="page-2"
                    )
                return HotelPage(hotels=(Hotel("b", "d"),), next_cursor=None)

        provider = FakeProvider()
        store = MemoryStore()
        service = HotelIngestionService(
            provider, store, checkpoints=store, page_size=1, max_pages=5
        )
        report = service.ingest("d")
        self.assertEqual(provider.calls, 2)
        self.assertEqual(report.fetched, 2)
        self.assertEqual(report.upserted, 2)
        self.assertTrue(report.exhausted)
        self.assertEqual(store.hotel_count(), 2)
        self.assertEqual(store.get_checkpoint("hotels:d"), "")

    def test_evaluation_applies_time_split_and_buckets(self) -> None:
        self.store.upsert_bookings(
            [
                Booking(
                    "b1", "u1", "h1", "d1", 100.0, datetime(2025, 1, 10)
                ),
                Booking(
                    "b2", "u1", "h2", "d1", 200.0, datetime(2025, 2, 10)
                ),
            ]
        )
        evaluator = OfflineEvaluator(self.recommender, self.store, self.catalog)
        report = evaluator.run(datetime(2025, 1, 20, tzinfo=timezone.utc), k=10)
        self.assertEqual(report.cases, 1)
        bucket = next(item for item in report.buckets if item.label == "1-3")
        self.assertEqual(bucket.cases, 1)
        self.assertGreaterEqual(report.overall_ndcg, 0.0)


class AcceptanceTests(unittest.TestCase):
    def test_comparison_uses_same_cases_and_group_prior_baseline(self) -> None:
        store = MemoryStore()
        hotels = [
            hotel("h1", "d1", price=100.0, star=3.0, rating=7.0),
            hotel("h2", "d1", price=200.0, star=4.0, rating=9.0),
        ]
        store.upsert_hotels(hotels)
        catalog = Catalog.build(hotels, cutoffs=(150.0,), labels=("low", "high"))
        destination_type = catalog.type_by_destination["d1"]
        prior = neutral_prior(destination_type)
        store.put_prior(prior)
        store.put_params(
            ContextParams(
                user_id="u1",
                destination_type=destination_type,
                wtp={"star_4": NormalPosterior(mean=1.0, var=0.01)},
                alpha=NormalPosterior(mean=0.0, var=0.01),
                cluster_freq={},
            )
        )
        store.upsert_bookings(
            [
                Booking("b1", "u1", "h1", "d1", 100.0, datetime(2025, 1, 10)),
                Booking("b2", "u1", "h2", "d1", 200.0, datetime(2025, 2, 10)),
            ]
        )

        def recommender(*, personalize: bool) -> RecommendationService:
            return RecommendationService(
                store,
                store,
                AttributeClusterRecall(),
                LinearWtpRanker(),
                personalize=personalize,
            )

        evaluator = OfflineEvaluator(
            recommender(personalize=True),
            store,
            catalog,
            baseline=recommender(personalize=False),
        )
        comparison = evaluator.compare(datetime(2025, 1, 20), k=10)
        self.assertEqual(comparison.cases, 1)
        self.assertEqual(comparison.personalized.cases, 1)
        bucket = next(item for item in comparison.buckets if item.label == "1-3")
        self.assertEqual(bucket.cases, 1)
        self.assertGreater(bucket.delta_ndcg, 0.0)
        self.assertIn("group-prior baseline ignores user parameters", comparison.notes)

    def test_alpha_drift_compares_low_and_high_types(self) -> None:
        store = MemoryStore()
        hotels = [
            hotel("h1", "d-low", price=100.0, star=3.0, rating=8.0),
            hotel("h2", "d-high", price=400.0, star=4.0, rating=8.0),
        ]
        store.upsert_hotels(hotels)
        catalog = Catalog.build(hotels, cutoffs=(150.0,), labels=("low", "high"))
        self.assertEqual(catalog.type_by_destination["d-low"], "low")
        self.assertEqual(catalog.type_by_destination["d-high"], "high")

        low_prior = neutral_prior("low")
        high_prior = neutral_prior("high")
        store.put_prior(low_prior)
        store.put_prior(high_prior)
        store.put_params(
            ContextParams(
                "u1",
                "low",
                {"star_4": NormalPosterior(mean=0.0, var=0.01)},
                NormalPosterior(mean=0.2, var=0.01),
                {},
            )
        )
        store.put_params(
            ContextParams(
                "u1",
                "high",
                {"star_4": NormalPosterior(mean=0.0, var=0.01)},
                NormalPosterior(mean=0.6, var=0.01),
                {},
            )
        )
        store.upsert_bookings(
            [Booking("b1", "u1", "h1", "d-low", 100.0, datetime(2025, 1, 10))]
        )

        report = alpha_drift_report(store, ("low", "high"))
        self.assertEqual(report.users_with_multiple_types, 1)
        self.assertEqual(len(report.pairs), 1)
        self.assertEqual(report.positive_pairs, 1)
        pair = report.pairs[0]
        self.assertEqual((pair.low_type, pair.high_type), ("low", "high"))
        self.assertAlmostEqual(pair.delta, 0.4)


class ResidualTests(unittest.TestCase):
    def test_pu_trainer_learns_synthetic_preference_and_round_trips(self) -> None:
        store = MemoryStore()
        hotels = [
            hotel("good", "d1", price=200.0, star=4.0, rating=9.0),
            hotel("bad", "d1", price=100.0, star=2.0, rating=6.0),
        ]
        store.upsert_hotels(hotels)
        store.upsert_bookings(
            [
                Booking(
                    "b1",
                    "u1",
                    "good",
                    "d1",
                    200.0,
                    datetime(2025, 1, 10),
                )
            ]
        )
        catalog = Catalog.build(hotels, cutoffs=(150.0,), labels=("low", "high"))
        config = ResidualTrainingConfig(
            type_labels=("low", "high"),
            hidden=4,
            epochs=200,
            learning_rate=0.1,
            negatives_per_booking=1,
            seed=7,
        )
        ranker, report = ResidualTrainer(
            store, store, store, catalog, config=config
        ).train(datetime(2025, 6, 1))
        self.assertEqual(report.examples, 2)
        self.assertEqual(report.positives, 1)
        self.assertEqual(report.negatives, 1)

        prior = neutral_prior("high")
        wtp = resolve_wtp(None, prior, feature_names=FEATURE_NAMES)
        alpha = resolve_alpha(None, prior)
        stats = catalog.stats["d1"]

        def vector(hotel_id: str, price: float) -> tuple[float, ...]:
            return residual_vector(
                wtp=wtp,
                alpha=alpha,
                features=catalog.features_by_hotel[hotel_id],
                price_percentile=stats.price_percentile(price),
                destination_type="high",
                feature_names=FEATURE_NAMES,
                type_labels=("low", "high"),
            )

        good = vector("good", 200.0)
        bad = vector("bad", 100.0)
        self.assertGreater(ranker.model.predict(good), ranker.model.predict(bad))

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "residual.json"
            ranker.save(path)
            loaded = ResidualRanker.load(path)
        self.assertAlmostEqual(
            loaded.model.predict(good), ranker.model.predict(good)
        )

        recommender = RecommendationService(
            store,
            store,
            AttributeClusterRecall(),
            LinearWtpRanker(),
            adjusters=(loaded,),
        )
        result = recommender.recommend("u1", "d1", catalog, k=10)
        self.assertEqual(result.applied_adjusters, ("ResidualRanker",))
        self.assertTrue(result.items)
        self.assertTrue(
            all("residual" in item.contributions for item in result.items)
        )

    def test_pu_weight_penalizes_likely_hidden_positive(self) -> None:
        store = MemoryStore()
        hotels = [
            hotel("chosen", "d1", price=200.0, star=4.0, rating=8.0),
            hotel("near", "d1", price=200.0, star=4.0, rating=8.0),
            hotel("far", "d1", price=100.0, star=2.0, rating=4.0),
        ]
        store.upsert_hotels(hotels)
        store.upsert_bookings(
            [Booking("b1", "u1", "chosen", "d1", 200.0, datetime(2025, 1, 10))]
        )
        prior = neutral_prior("high")
        store.put_prior(prior)
        store.put_params(
            ContextParams(
                user_id="u1",
                destination_type="high",
                wtp={
                    name: NormalPosterior(
                        mean=2.0 if name == "star_4" else 0.0,
                        var=0.01 if name == "star_4" else 0.25,
                    )
                    for name in FEATURE_NAMES
                },
                alpha=NormalPosterior(mean=0.1, var=0.01),
                cluster_freq={},
            )
        )
        catalog = Catalog.build(hotels, cutoffs=(150.0,), labels=("low", "high"))
        trainer = ResidualTrainer(
            store,
            store,
            store,
            catalog,
            config=ResidualTrainingConfig(
                type_labels=("low", "high"),
                hidden=2,
                epochs=1,
                negatives_per_booking=2,
                hard_fraction=1.0,
            ),
        )
        examples, bookings_used = trainer._examples(datetime(2025, 6, 1))
        self.assertEqual(bookings_used, 1)
        self.assertEqual([example.label for example in examples], [1.0, 0.0, 0.0])
        near_weight, far_weight = examples[1].weight, examples[2].weight
        self.assertLess(near_weight, far_weight)


class SqliteTests(unittest.TestCase):
    def test_round_trip_hotels_params_and_priors(self) -> None:
        with TemporaryDirectory() as tmp:
            store = SqliteStore(Path(tmp) / "test.db")
            store.init_schema()
            store.upsert_hotels(
                [
                    Hotel(
                        "h1",
                        "d1",
                        price_min=90.0,
                        price_med=99.5,
                        price_max=120.0,
                        star=4,
                        rating=8.4,
                        brand="X",
                        free_cancellation=True,
                        breakfast=False,
                    )
                ]
            )
            expected = Hotel(
                "h1",
                "d1",
                price_min=90.0,
                price_med=99.5,
                price_max=120.0,
                star=4.0,
                rating=8.4,
                free_cancellation=True,
                breakfast=False,
            )
            store.put_params(
                ContextParams(
                    "u1",
                    "tier_low",
                    {"star_4": NormalPosterior(0.2, 0.05)},
                    NormalPosterior(0.1, 0.2),
                    {"star_4|chain_brand": 2},
                )
            )
            store.put_prior(
                GroupPrior(
                    "tier_low",
                    {"star_4": NormalPosterior(0.1, 0.3)},
                    NormalPosterior(0.4, 0.2),
                    {"star_4|chain_brand": 0.7},
                )
            )

            loaded = store.get_hotel("h1")
            assert loaded is not None
            self.assertEqual(loaded.hotel_id, "h1")
            self.assertEqual(
                (loaded.price_min, loaded.price_med, loaded.price_max),
                (90.0, 99.5, 120.0),
            )
            self.assertEqual(loaded.free_cancellation, expected.free_cancellation)
            self.assertIs(loaded.breakfast, False)

            params = store.get_params("u1", "tier_low")
            assert params is not None
            self.assertAlmostEqual(params.wtp["star_4"].mean, 0.2)
            self.assertEqual(params.cluster_freq["star_4|chain_brand"], 2)

            prior = store.get_prior("tier_low")
            assert prior is not None
            self.assertAlmostEqual(prior.alpha.mean, 0.4)
            self.assertAlmostEqual(prior.cluster_weights["star_4|chain_brand"], 0.7)

    def test_migrates_legacy_single_price_column(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE hotels (
                    hotel_id TEXT PRIMARY KEY,
                    destination_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '',
                    price REAL,
                    star REAL,
                    rating REAL,
                    brand TEXT,
                    free_cancellation INTEGER,
                    breakfast INTEGER,
                    distance_km REAL,
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT
                );
                INSERT INTO hotels (hotel_id, destination_id, price)
                VALUES ('old', 'd1', 123.0);
                """
            )
            connection.commit()
            connection.close()

            store = SqliteStore(path)
            store.init_schema()
            loaded = store.get_hotel("old")
            assert loaded is not None
            self.assertEqual(
                (loaded.price_min, loaded.price_med, loaded.price_max),
                (123.0, 123.0, 123.0),
            )


if __name__ == "__main__":
    unittest.main()
