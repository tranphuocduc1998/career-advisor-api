# evaluate_all_baselines.py
# Chạy đánh giá cả 4 baseline trên ground truth
# Xuất kết quả ra bảng và file JSON

import asyncio
import json
import random
from pathlib import Path

from app.db.data_loader import load_eligible_majors
from app.services.riasec_matcher import (
    build_major_riasec_map,
    get_riasec_match_percent,
)
from app.services.subject_calculator import (
    build_combination_subject_map,
    calculate_combo_scores,
    get_best_combo_for_major,
)
from app.services.score_calculators import compute_safety_score
from app.services.content_based import group_rows_by_major
from app.services.hybrid_fixed import extract_major_combinations
from app.services.proposed_method import get_optimal_weights
from app.services.ground_truth import load_ground_truth
from app.services.evaluator import (
    evaluate_single,
    evaluate_dataset,
    EvalResult,
)

ADMISSION_YEAR = 2026
K = 3  # K tối ưu từ Grid Search
RESULT_PATH = Path("app/data/evaluation_result.json")


# ============================================================
# BASELINE 1: RANDOM
# ============================================================

def recommend_random(
    major_codes: list[str],
    top_n: int,
) -> list[str]:
    """Random chọn top_n ngành từ danh sách"""
    return random.sample(major_codes, k=min(top_n, len(major_codes)))


# ============================================================
# BASELINE 2: CONTENT-BASED (HOLLAND ONLY)
# ============================================================

def recommend_content_based(
    top_code: str,
    major_ids: list[str],
    major_codes: dict[str, str],
    major_riasec_map: dict,
    top_n: int,
) -> list[str]:
    """Xếp hạng theo RIASEC match score"""
    scored = []
    for major_id in major_ids:
        match = get_riasec_match_percent(top_code, major_id, major_riasec_map)
        scored.append((major_codes[major_id], match))

    scored.sort(key=lambda x: x[1], reverse=True)
    return [code for code, _ in scored[:top_n]]


# ============================================================
# BASELINE 3 & 4: HYBRID (dùng chung hàm, khác trọng số)
# ============================================================

def recommend_hybrid(
    top_code: str,
    student_scores: dict[str, float],
    grouped: dict,
    major_riasec_map: dict,
    combo_map: dict,
    weights: dict[str, float],
    top_n: int,
) -> list[str]:
    """
    Tính FinalScore = α·RIASEC + β·Subject + γ·Safety + δ·Geo
    Geo = 0 trong đánh giá (không có thông tin địa lý trong ground truth)
    """
    combo_results = calculate_combo_scores(student_scores, combo_map)
    major_combinations = extract_major_combinations(
        [row for rows in grouped.values() for row in rows]
    )

    scored = []
    for major_id, rows in grouped.items():
        # RIASEC
        riasec = get_riasec_match_percent(
            top_code, major_id, major_riasec_map
        ) / 100

        # Subject
        major_combos = major_combinations.get(major_id, [])
        best_combo, best_total, subject = get_best_combo_for_major(
            major_combinations=major_combos,
            combo_results=combo_results,
        )
        if not best_combo:
            continue

        # Safety
        best_cutoff = 0.0
        for row in rows:
            if row["combination_code"] == best_combo:
                cutoff = float(row["cutoff_score"])
                if best_total >= cutoff and cutoff > best_cutoff:
                    best_cutoff = cutoff

        if best_cutoff == 0.0:
            continue

        safety = compute_safety_score(best_total, best_cutoff)

        final = (
            weights["alpha"] * riasec +
            weights["beta"]  * subject +
            weights["gamma"] * safety
            # delta * geo = 0
        )

        major_code = rows[0]["major_code"]
        scored.append((major_code, final))

    scored.sort(key=lambda x: x[1], reverse=True)
    return [code for code, _ in scored[:top_n]]


# ============================================================
# ĐÁNH GIÁ TOÀN BỘ
# ============================================================

async def evaluate_all():
    print("=" * 60)
    print("ĐÁNH GIÁ 4 BASELINE")
    print(f"K = {K} | Admission Year = {ADMISSION_YEAR}")
    print("=" * 60)

    # Load data
    print("\nĐang load dữ liệu...")
    rows, major_riasec_map, combo_map = await asyncio.gather(
        load_eligible_majors(admission_year=ADMISSION_YEAR),
        build_major_riasec_map(),
        build_combination_subject_map(),
    )
    ground_truth = load_ground_truth()

    grouped = group_rows_by_major(rows)
    all_major_ids = list(grouped.keys())
    all_major_codes_list = list({
        row["major_code"]
        for rows in grouped.values()
        for row in rows
    })

    # Map major_id → major_code
    major_id_to_code = {
        major_id: rows[0]["major_code"]
        for major_id, rows in grouped.items()
    }

    # Trọng số B3 cố định và B4 tối ưu
    weights_b3 = {"alpha": 0.40, "beta": 0.25, "gamma": 0.25}
    weights_b4_raw = get_optimal_weights()
    weights_b4 = {
        "alpha": weights_b4_raw["alpha"],
        "beta":  weights_b4_raw["beta"],
        "gamma": weights_b4_raw["gamma"],
    }

    print(f"Ngành hợp lệ      : {len(grouped)}")
    print(f"Hồ sơ ground truth: {len(ground_truth)}")
    print(f"Trọng số B3       : α={weights_b3['alpha']} β={weights_b3['beta']} γ={weights_b3['gamma']}")
    print(f"Trọng số B4       : α={weights_b4['alpha']} β={weights_b4['beta']} γ={weights_b4['gamma']}")

    # Chạy 4 baseline
    results_b1: list[EvalResult] = []
    results_b2: list[EvalResult] = []
    results_b3: list[EvalResult] = []
    results_b4: list[EvalResult] = []

    print(f"\nĐang đánh giá {len(ground_truth)} hồ sơ...\n")

    for i, profile in enumerate(ground_truth):
        sid     = profile["student_id"]
        code    = profile["top_code"]
        scores  = profile["scores"]
        relevant = profile["relevant_majors"]

        # B1: Random
        rec_b1 = recommend_random(all_major_codes_list, K)

        # B2: Content-Based
        rec_b2 = recommend_content_based(
            top_code=code,
            major_ids=all_major_ids,
            major_codes=major_id_to_code,
            major_riasec_map=major_riasec_map,
            top_n=K,
        )

        # B3: Hybrid Fixed
        rec_b3 = recommend_hybrid(
            top_code=code,
            student_scores=scores,
            grouped=grouped,
            major_riasec_map=major_riasec_map,
            combo_map=combo_map,
            weights=weights_b3,
            top_n=K,
        )

        # B4: Proposed
        rec_b4 = recommend_hybrid(
            top_code=code,
            student_scores=scores,
            grouped=grouped,
            major_riasec_map=major_riasec_map,
            combo_map=combo_map,
            weights=weights_b4,
            top_n=K,
        )

        results_b1.append(evaluate_single(sid, rec_b1, relevant, K))
        results_b2.append(evaluate_single(sid, rec_b2, relevant, K))
        results_b3.append(evaluate_single(sid, rec_b3, relevant, K))
        results_b4.append(evaluate_single(sid, rec_b4, relevant, K))

        if (i + 1) % 10 == 0:
            print(f"  [{i+1:3d}/{len(ground_truth)}] Hoàn thành")

    # Tổng hợp kết quả
    agg_b1 = evaluate_dataset(results_b1, K)
    agg_b2 = evaluate_dataset(results_b2, K)
    agg_b3 = evaluate_dataset(results_b3, K)
    agg_b4 = evaluate_dataset(results_b4, K)

    # In bảng kết quả
    print()
    print("=" * 60)
    print(f"{'Baseline':<35} {'P@3':>6} {'NDCG@3':>8} {'Combined':>10}")
    print("-" * 60)
    print(f"{'B1 — Random Recommender':<35} {agg_b1.mean_precision:>6.4f} {agg_b1.mean_ndcg:>8.4f} {agg_b1.mean_combined:>10.4f}")
    print(f"{'B2 — Content-Based (Holland Only)':<35} {agg_b2.mean_precision:>6.4f} {agg_b2.mean_ndcg:>8.4f} {agg_b2.mean_combined:>10.4f}")
    print(f"{'B3 — Hybrid Fixed Weights':<35} {agg_b3.mean_precision:>6.4f} {agg_b3.mean_ndcg:>8.4f} {agg_b3.mean_combined:>10.4f}")
    print(f"{'B4 — Proposed Method (Optimal)':<35} {agg_b4.mean_precision:>6.4f} {agg_b4.mean_ndcg:>8.4f} {agg_b4.mean_combined:>10.4f}")
    print("=" * 60)

    # Tính cải tiến so với B3
    improve_p = ((agg_b4.mean_precision - agg_b3.mean_precision)
                 / agg_b3.mean_precision * 100) if agg_b3.mean_precision > 0 else 0
    improve_n = ((agg_b4.mean_ndcg - agg_b3.mean_ndcg)
                 / agg_b3.mean_ndcg * 100) if agg_b3.mean_ndcg > 0 else 0

    print(f"\nCải tiến B4 so với B3:")
    print(f"  Precision@3 : {improve_p:+.2f}%")
    print(f"  NDCG@3      : {improve_n:+.2f}%")

    # Lưu kết quả
    output = {
        "k": K,
        "baselines": {
            "B1_Random": {
                "precision": agg_b1.mean_precision,
                "ndcg":      agg_b1.mean_ndcg,
                "combined":  agg_b1.mean_combined,
            },
            "B2_ContentBased": {
                "precision": agg_b2.mean_precision,
                "ndcg":      agg_b2.mean_ndcg,
                "combined":  agg_b2.mean_combined,
            },
            "B3_HybridFixed": {
                "precision": agg_b3.mean_precision,
                "ndcg":      agg_b3.mean_ndcg,
                "combined":  agg_b3.mean_combined,
            },
            "B4_Proposed": {
                "precision": agg_b4.mean_precision,
                "ndcg":      agg_b4.mean_ndcg,
                "combined":  agg_b4.mean_combined,
            },
        },
        "improvement_b4_vs_b3": {
            "precision_pct": round(improve_p, 2),
            "ndcg_pct":      round(improve_n, 2),
        }
    }

    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(RESULT_PATH, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"\n✅ Đã lưu kết quả: {RESULT_PATH}")
    return output


if __name__ == "__main__":
    asyncio.run(evaluate_all())