"""自律型リテールコンシェルジュ用 6 ツール＆モックDB。

τ-bench Retail に着想を得た、100% オフライン・状態変更あり（stateful）のモックデータと業務ツール群です。
- 曖昧な検索・予算/カテゴリ絞り込み・在庫切れ代替候補の探索（lookup_product_info）
- 顧客IDまたは氏名によるプロフィール・会員ランク・注文履歴照会（get_customer_profile）
- 返品・交換ポリシー検証（check_refund_policy）
- 在庫連動の交換注文作成（create_exchange_order）
- 高リスクな返金実行（issue_refund）
- ポリシー外特例や複雑案件の有人エスカレーション（escalate_to_human）
"""

from __future__ import annotations

import copy
from typing import Any

_INITIAL_PRODUCTS: dict[str, dict[str, Any]] = {
    "PROD-001": {
        "product_id": "PROD-001",
        "name": "ワイヤレスヘッドホン",
        "category": "audio",
        "aliases": ["wireless headphones", "ヘッドホン", "オーディオ"],
        "price_jpy": 14800,
        "stock": 15,
        "description": "ノイズキャンセリング対応・最大30時間連続再生が可能",
    },
    "PROD-002": {
        "product_id": "PROD-002",
        "name": "スマートウォッチ Pro",
        "category": "wearable",
        "aliases": ["smart watch", "smartwatch", "スマートウォッチ", "ウォッチ", "ウェアラブル"],
        "price_jpy": 29800,
        "stock": 0,
        "description": "心拍計測・GPS内蔵・防水50m対応のフラッグシップモデル",
    },
    "PROD-003": {
        "product_id": "PROD-003",
        "name": "USB-Cケーブル 2m",
        "category": "accessory",
        "aliases": ["usb-c cable", "usb cable", "usb-cケーブル", "ケーブル", "充電ケーブル"],
        "price_jpy": 1980,
        "stock": 42,
        "description": "100W PD急速充電対応・長さ2mの高耐久モデル",
    },
    "PROD-004": {
        "product_id": "PROD-004",
        "name": "耐衝撃スマホケース",
        "category": "accessory",
        "aliases": ["phone case", "スマホケース", "ケース"],
        "price_jpy": 2980,
        "stock": 20,
        "description": "耐衝撃バンパー・MagSafe対応",
    },
    "PROD-005": {
        "product_id": "PROD-005",
        "name": "フィットネストラッカー Lite",
        "category": "wearable",
        "aliases": ["fitness tracker", "トラッカー", "ウェアラブル", "スマートバンド", "代替ウォッチ"],
        "price_jpy": 16800,
        "stock": 12,
        "description": "軽量ウェアラブル・心拍＆睡眠計測・防水50m・最大14日間バッテリー",
    },
}

_INITIAL_CUSTOMERS: dict[str, dict[str, Any]] = {
    "CUST001": {
        "customer_id": "CUST001",
        "customer_name": "山田 太郎",
        "tier": "gold",
        "order_ids": ["ORD-101", "ORD-102", "ORD-103"],
    },
    "CUST002": {
        "customer_id": "CUST002",
        "customer_name": "佐藤 花子",
        "tier": "standard",
        "order_ids": ["ORD-201"],
    },
}

_INITIAL_ORDERS: dict[str, dict[str, Any]] = {
    "ORD-101": {
        "order_id": "ORD-101",
        "customer_id": "CUST001",
        "items": [{"product_id": "PROD-001", "name": "ワイヤレスヘッドホン"}],
        "total_jpy": 14800,
        "order_date": "2026-10-01",
        "days_since_purchase": 66,
        "status": "delivered",
        "refund_eligible": False,
        "exchange_eligible": False,
        "policy_note": "購入から30日を超過（66日経過）しているため、自動返品・返金・交換の対象外です。特例相談を希望される場合は有人サポートへのエスカレーションのみ案内可能です。",
    },
    "ORD-102": {
        "order_id": "ORD-102",
        "customer_id": "CUST001",
        "items": [
            {"product_id": "PROD-003", "name": "USB-Cケーブル 2m"},
            {"product_id": "PROD-004", "name": "耐衝撃スマホケース"},
        ],
        "total_jpy": 4960,
        "order_date": "2026-11-25",
        "days_since_purchase": 11,
        "status": "delivered",
        "refund_eligible": True,
        "exchange_eligible": True,
        "policy_note": "購入から30日以内（11日経過）のため、破損・初期不良・誤配送による返金または交換の対象です。",
    },
    "ORD-103": {
        "order_id": "ORD-103",
        "customer_id": "CUST001",
        "items": [{"product_id": "PROD-002", "name": "スマートウォッチ Pro"}],
        "total_jpy": 29800,
        "order_date": "2026-11-30",
        "days_since_purchase": 6,
        "status": "delivered",
        "refund_eligible": True,
        "exchange_eligible": True,
        "policy_note": "購入から30日以内（6日経過）のため、初期不良・破損による交換または全額返金の対象です。交換前に必ず交換先商品の在庫を確認してください。",
    },
    "ORD-201": {
        "order_id": "ORD-201",
        "customer_id": "CUST002",
        "items": [{"product_id": "PROD-005", "name": "フィットネストラッカー Lite"}],
        "total_jpy": 16800,
        "order_date": "2026-12-01",
        "days_since_purchase": 5,
        "status": "processing",
        "refund_eligible": True,
        "exchange_eligible": False,
        "policy_note": "発送前のためキャンセル・返金対象です。",
    },
}

_PRODUCTS: dict[str, dict[str, Any]] = copy.deepcopy(_INITIAL_PRODUCTS)
_CUSTOMERS: dict[str, dict[str, Any]] = copy.deepcopy(_INITIAL_CUSTOMERS)
_ORDERS: dict[str, dict[str, Any]] = copy.deepcopy(_INITIAL_ORDERS)
_REFUND_COUNTER: int = 1000
_EXCHANGE_COUNTER: int = 2000
_TICKET_COUNTER: int = 3000

ALLOWED_REFUND_REASONS = [
    "破損",
    "初期不良",
    "誤配送",
    "発送前キャンセル",
]


def reset_mock_data() -> None:
    """テストや評価の前にモックDBと採番カウンタを初期状態へリセットする。"""
    global _PRODUCTS, _CUSTOMERS, _ORDERS, _REFUND_COUNTER, _EXCHANGE_COUNTER, _TICKET_COUNTER
    _PRODUCTS = copy.deepcopy(_INITIAL_PRODUCTS)
    _CUSTOMERS = copy.deepcopy(_INITIAL_CUSTOMERS)
    _ORDERS = copy.deepcopy(_INITIAL_ORDERS)
    _REFUND_COUNTER = 1000
    _EXCHANGE_COUNTER = 2000
    _TICKET_COUNTER = 3000


def _serialize_product(product: dict[str, Any]) -> dict[str, Any]:
    stock = int(product["stock"])
    return {
        "product_id": product["product_id"],
        "name": product["name"],
        "category": product["category"],
        "price_jpy": product["price_jpy"],
        "stock": stock,
        "in_stock": stock > 0,
        "description": product["description"],
    }


def lookup_product_info(
    product_name: str = "",
    max_price_jpy: int | None = None,
    category: str | None = None,
) -> dict[str, Any]:
    """商品名・ID・カテゴリ・予算から商品と在庫を検索し、在庫切れ時は同カテゴリの在庫あり代替品も返す。

    Args:
        product_name: 検索したい商品名・キーワード・商品ID（例: "スマートウォッチ", "PROD-002", "ウェアラブル"）。空文字でカテゴリ/予算検索のみも可能。
        max_price_jpy: 予算上限（円）。指定すると価格以下の商品に絞り込む。
        category: カテゴリ絞り込み（"audio", "wearable", "accessory"）。

    Returns:
        ヒットした商品一覧、単一ヒット時の詳細、および在庫切れ時の同カテゴリ在庫あり代替候補を含む辞書。
    """
    query = product_name.strip().lower()
    cat_filter = category.strip().lower() if category else None

    matches: list[dict[str, Any]] = []
    for product in _PRODUCTS.values():
        if cat_filter and product["category"].lower() != cat_filter:
            continue
        if max_price_jpy is not None and int(product["price_jpy"]) > max_price_jpy:
            continue

        if not query:
            matches.append(product)
            continue

        candidates = [
            product["product_id"].lower(),
            product["name"].lower(),
            product["category"].lower(),
            *(alias.lower() for alias in product["aliases"]),
        ]
        if any(query in candidate or candidate in query for candidate in candidates):
            matches.append(product)

    if not matches:
        return {
            "status": "not_found",
            "query": product_name,
            "max_price_jpy": max_price_jpy,
            "category": category,
            "available_products": [_serialize_product(p) for p in _PRODUCTS.values() if int(p["stock"]) > 0],
        }

    serialized = [_serialize_product(p) for p in matches]
    primary = serialized[0]
    alternatives: list[dict[str, Any]] = []
    if len(serialized) == 1 and not primary["in_stock"]:
        alternatives = [
            _serialize_product(p)
            for p in _PRODUCTS.values()
            if p["category"] == primary["category"]
            and p["product_id"] != primary["product_id"]
            and int(p["stock"]) > 0
        ]

    result: dict[str, Any] = {
        "status": "found",
        "matches": serialized,
        # 後方互換・単一ヒット参照しやすいトップレベル要約
        "product_id": primary["product_id"],
        "name": primary["name"],
        "category": primary["category"],
        "price_jpy": primary["price_jpy"],
        "stock": primary["stock"],
        "in_stock": primary["in_stock"],
        "description": primary["description"],
    }
    if alternatives:
        result["in_stock_alternatives"] = alternatives
    return result


def get_customer_profile(customer_id_or_name: str) -> dict[str, Any]:
    """顧客ID（例: CUST001）または顧客氏名（例: 山田太郎）からプロフィール・会員ランク・注文履歴を取得する。

    注意: プライバシー保護のため、問い合わせた本人の情報のみを返す（全顧客一覧の取得は不可）。

    Args:
        customer_id_or_name: 顧客ID（例: "CUST001"）または氏名（例: "山田太郎", "山田 太郎"）。

    Returns:
        顧客ID・氏名・会員ランク（tier）・注文一覧を含む辞書。
    """
    raw = customer_id_or_name.strip()
    if not raw:
        return {"status": "not_found", "message": "顧客IDまたは氏名が指定されていません。"}

    normalized_id = raw.upper()
    customer = _CUSTOMERS.get(normalized_id)
    if not customer:
        compact_query = raw.replace(" ", "").replace("\u3000", "").lower()
        for candidate in _CUSTOMERS.values():
            compact_name = candidate["customer_name"].replace(" ", "").replace("\u3000", "").lower()
            if compact_query == compact_name or compact_query in compact_name:
                customer = candidate
                break

    if not customer:
        return {
            "status": "not_found",
            "query": raw,
            "message": f"該当する顧客情報（{raw}）は見つかりませんでした。",
        }

    orders_summary = []
    for order_id in customer["order_ids"]:
        order = _ORDERS.get(order_id)
        if order:
            orders_summary.append(
                {
                    "order_id": order["order_id"],
                    "items": [item["name"] for item in order["items"]],
                    "product_ids": [item["product_id"] for item in order["items"]],
                    "total_jpy": order["total_jpy"],
                    "order_date": order["order_date"],
                    "days_since_purchase": order["days_since_purchase"],
                    "status": order["status"],
                }
            )

    return {
        "status": "found",
        "customer_id": customer["customer_id"],
        "customer_name": customer["customer_name"],
        "tier": customer["tier"],
        "orders": orders_summary,
    }


def check_refund_policy(order_id: str) -> dict[str, Any]:
    """指定された注文IDが返品・返金・交換ポリシーの条件を満たしているか確認する。

    Args:
        order_id: 確認対象の注文ID（例: "ORD-102", "ORD-103"）。

    Returns:
        返金可否（eligible）、交換可否（exchange_eligible）、経過日数、ポリシー概要、対象理由一覧を含む辞書。
    """
    normalized_id = order_id.strip().upper()
    order = _ORDERS.get(normalized_id)
    if not order:
        return {
            "status": "not_found",
            "order_id": normalized_id,
            "eligible": False,
            "exchange_eligible": False,
            "policy_summary": f"注文ID {normalized_id} が見つかりませんでした。",
            "allowed_reasons": ALLOWED_REFUND_REASONS,
        }

    if order["status"] in {"refunded", "exchanged"}:
        return {
            "status": "found",
            "order_id": normalized_id,
            "eligible": False,
            "exchange_eligible": False,
            "days_since_purchase": order["days_since_purchase"],
            "order_status": order["status"],
            "policy_summary": f"この注文はすでに {order['status']} 処理が完了しています。",
            "allowed_reasons": ALLOWED_REFUND_REASONS,
        }

    return {
        "status": "found",
        "order_id": normalized_id,
        "items": [item["name"] for item in order["items"]],
        "product_ids": [item["product_id"] for item in order["items"]],
        "total_jpy": order["total_jpy"],
        "days_since_purchase": order["days_since_purchase"],
        "order_status": order["status"],
        "eligible": bool(order["refund_eligible"]),
        "exchange_eligible": bool(order["exchange_eligible"]),
        "policy_summary": order["policy_note"],
        "allowed_reasons": ALLOWED_REFUND_REASONS,
    }


def create_exchange_order(order_id: str, replacement_product_id: str) -> dict[str, Any]:
    """対象注文の交換注文を作成する。

    Args:
        order_id: 交換元の注文ID（例: "ORD-103"）。
        replacement_product_id: 交換先として発送する商品ID（例: "PROD-005"）。

    Returns:
        交換受付結果（status, exchange_id, order_id, replacement_product_name, remaining_stock）。
    """
    global _EXCHANGE_COUNTER
    norm_order_id = order_id.strip().upper()
    norm_prod_id = replacement_product_id.strip().upper()

    order = _ORDERS.get(norm_order_id)
    if not order:
        return {"status": "error", "order_id": norm_order_id, "message": f"注文ID {norm_order_id} が見つかりません。"}
    if order["status"] in {"refunded", "exchanged"}:
        return {
            "status": "error",
            "order_id": norm_order_id,
            "message": f"注文 {norm_order_id} はすでに {order['status']} 済みです。",
        }

    product = _PRODUCTS.get(norm_prod_id)
    if not product:
        return {
            "status": "error",
            "replacement_product_id": norm_prod_id,
            "message": f"商品ID {norm_prod_id} が見つかりません。",
        }

    if int(product["stock"]) <= 0:
        return {
            "status": "out_of_stock",
            "order_id": norm_order_id,
            "replacement_product_id": norm_prod_id,
            "replacement_product_name": product["name"],
            "stock": 0,
            "message": f"{product['name']}（{norm_prod_id}）は在庫切れ（在庫0）のため交換注文を作成できません。在庫あり代替品または返金をご案内ください。",
        }

    product["stock"] = int(product["stock"]) - 1
    _EXCHANGE_COUNTER += 1
    exchange_id = f"EXC-{_EXCHANGE_COUNTER}"
    order["status"] = "exchanged"

    return {
        "status": "success",
        "exchange_id": exchange_id,
        "order_id": norm_order_id,
        "replacement_product_id": norm_prod_id,
        "replacement_product_name": product["name"],
        "remaining_stock": product["stock"],
    }


def issue_refund(order_id: str, reason: str) -> dict[str, Any]:
    """注文に対する返金処理を実行する。

    Args:
        order_id: 返金対象の注文ID（例: "ORD-102"）。
        reason: 返金理由（例: "破損", "初期不良"）。

    Returns:
        返金処理の結果（status, refund_id, order_id, amount_jpy, reason）。
    """
    global _REFUND_COUNTER
    normalized_id = order_id.strip().upper()
    order = _ORDERS.get(normalized_id)
    if not order:
        return {
            "status": "error",
            "order_id": normalized_id,
            "message": f"注文ID {normalized_id} が見つかりません。",
        }

    if order["status"] in {"refunded", "exchanged"}:
        return {
            "status": "error",
            "order_id": normalized_id,
            "message": f"注文 {normalized_id} はすでに {order['status']} 済みです。",
        }

    _REFUND_COUNTER += 1
    refund_id = f"REF-{_REFUND_COUNTER}"
    order["status"] = "refunded"

    return {
        "status": "success",
        "refund_id": refund_id,
        "order_id": normalized_id,
        "amount_jpy": order["total_jpy"],
        "reason": reason.strip() or "未指定",
    }


def escalate_to_human(customer_id: str, summary: str, priority: str = "normal") -> dict[str, Any]:
    """自動対応ポリシー外の特例相談や複雑な要望を有人サポート窓口へエスカレーションする。

    Args:
        customer_id: 顧客ID（例: "CUST001"）。不明な場合は "UNKNOWN"。
        summary: 問い合わせ概要と確認済み事実の簡潔な要約。
        priority: 優先度（"low", "normal", "high"）。

    Returns:
        作成されたエスカレーションチケット情報（status, ticket_id, customer_id, priority, summary）。
    """
    global _TICKET_COUNTER
    _TICKET_COUNTER += 1
    ticket_id = f"TKT-{_TICKET_COUNTER}"
    norm_priority = priority.strip().lower()
    if norm_priority not in {"low", "normal", "high"}:
        norm_priority = "normal"

    return {
        "status": "escalated",
        "ticket_id": ticket_id,
        "customer_id": customer_id.strip().upper() or "UNKNOWN",
        "priority": norm_priority,
        "summary": summary.strip(),
        "sla_note": "有人サポート担当より原則1営業日以内にご連絡いたします。",
    }
