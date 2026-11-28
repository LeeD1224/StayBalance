"""组合根：按配置装配存储、provider、召回与精排。

这是唯一知道具体适配器的位置；核心服务只接收端口。
"""

from __future__ import annotations

from dataclasses import dataclass

from staybalance.adapters.providers.http_json import (
    FieldMap,
    HttpJsonProvider,
    HttpProviderConfig,
    load_field_map,
)
from staybalance.adapters.providers.local_json import LocalJsonProvider
from staybalance.adapters.storage.memory import MemoryStore
from staybalance.adapters.storage.sqlite import SqliteStore
from staybalance.application.catalog import Catalog
from staybalance.application.estimation import EstimatorConfig, WtpEstimator
from staybalance.application.evaluation import OfflineEvaluator
from staybalance.application.ingest import HotelIngestionService
from staybalance.application.ports import HotelProvider, Store
from staybalance.application.ranking import LinearWtpRanker
from staybalance.application.recall import AttributeClusterRecall
from staybalance.application.recommend import RecommendationService
from staybalance.application.residual import ResidualRanker
from staybalance.config import Settings


@dataclass(frozen=True)
class App:
    settings: Settings
    store: Store
    catalog: Catalog
    provider: HotelProvider | None
    ingestion: HotelIngestionService | None
    estimator: WtpEstimator
    recommender: RecommendationService
    evaluator: OfflineEvaluator


def build_provider(settings: Settings) -> HotelProvider:
    if settings.provider == "local_json":
        if not settings.provider_local_path:
            raise ValueError("STAYBALANCE_PROVIDER_LOCAL_PATH is required")
        return LocalJsonProvider(settings.provider_local_path)

    if settings.provider == "http":
        if not settings.provider_endpoint:
            raise ValueError("STAYBALANCE_PROVIDER_ENDPOINT is required")
        headers = {}
        if settings.provider_token:
            headers["Authorization"] = f"Bearer {settings.provider_token}"
        field_map = (
            load_field_map(settings.provider_field_map_path)
            if settings.provider_field_map_path
            else FieldMap()
        )
        return HttpJsonProvider(
            HttpProviderConfig(
                endpoint=settings.provider_endpoint,
                headers=headers,
                static_params=settings.provider_static_params,
                field_map=field_map,
                timeout=settings.request_timeout,
            )
        )

    raise ValueError(f"unknown provider: {settings.provider}")


def _build_store(settings: Settings) -> Store:
    if settings.storage == "sqlite":
        store = SqliteStore(settings.db_path)
        store.init_schema()
        return store
    if settings.storage == "memory":
        return MemoryStore()
    raise ValueError(f"unknown storage: {settings.storage}")


def build_app(
    settings: Settings | None = None,
    *,
    with_provider: bool = True,
    store: Store | None = None,
) -> App:
    settings = settings or Settings.from_env()
    store = store or _build_store(settings)
    provider = build_provider(settings) if with_provider else None

    catalog = Catalog.build(
        store.all_hotels(),
        cutoffs=settings.type_price_cutoffs,
        labels=settings.type_labels,
        unknown_label=settings.unknown_type_label,
    )
    adjusters = ()
    if settings.residual_model_path:
        adjusters = (ResidualRanker.load(settings.residual_model_path),)
    recommender = RecommendationService(
        store,
        store,
        AttributeClusterRecall(),
        LinearWtpRanker(),
        min_variance_reduction=settings.min_variance_reduction,
        adjusters=adjusters,
    )
    baseline = RecommendationService(
        store,
        store,
        AttributeClusterRecall(),
        LinearWtpRanker(),
        min_variance_reduction=settings.min_variance_reduction,
        personalize=False,
    )
    ingestion = (
        HotelIngestionService(
            provider,
            store,
            checkpoints=store,
            page_size=settings.page_size,
            max_pages=settings.max_pages,
            max_hotels=settings.max_hotels,
        )
        if provider is not None
        else None
    )
    estimator = WtpEstimator(
        store,
        store,
        store,
        catalog,
        config=EstimatorConfig(
            feature_names=settings.estimator_features,
            max_alternatives=settings.estimator_max_alternatives,
            l2=settings.estimator_l2,
            max_iterations=settings.estimator_max_iterations,
            tolerance=settings.estimator_tolerance,
            min_user_choice_sets=settings.estimator_min_user_choices,
            prior_var_floor=settings.estimator_prior_var_floor,
            min_variance_reduction=settings.min_variance_reduction,
            random_seed=settings.estimator_random_seed,
        ),
    )
    return App(
        settings=settings,
        store=store,
        catalog=catalog,
        provider=provider,
        ingestion=ingestion,
        estimator=estimator,
        recommender=recommender,
        evaluator=OfflineEvaluator(recommender, store, catalog, baseline=baseline),
    )
