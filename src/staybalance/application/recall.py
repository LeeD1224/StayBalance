"""属性簇召回（主路径）。

按用户在该目的地类型下的簇频次（不足时用群体簇权重）给候选排序，
同簇内按 hotel_id 保持确定性。配额与保底策略在候选上限内自然完成：
高频簇先占位，低频/未覆盖簇随后补齐。

ponytail: 当前没有 ANN；limit 只是截断，不是索引。目的地酒店规模上万时
接入两塔 ANN 或倒排索引，接口仍是 RecallStrategy。
"""

from __future__ import annotations

from staybalance.application.ports import Candidate, RecallContext


class AttributeClusterRecall:
    def recall(self, ctx: RecallContext) -> list[Candidate]:
        weights: dict[str, float] = {}
        if ctx.params is not None and ctx.params.cluster_freq:
            weights = {sig: float(count) for sig, count in ctx.params.cluster_freq.items()}
        elif ctx.prior.cluster_weights:
            weights = dict(ctx.prior.cluster_weights)

        def order_key(hotel_id: str) -> tuple[float, str, str]:
            signature = ctx.signature_by_hotel.get(hotel_id, "none")
            return (-weights.get(signature, 0.0), signature, hotel_id)

        ordered = sorted((hotel.hotel_id for hotel in ctx.hotels), key=order_key)
        return [
            Candidate(hotel_id=hotel_id, source="attribute_cluster")
            for hotel_id in ordered[: ctx.limit]
        ]
