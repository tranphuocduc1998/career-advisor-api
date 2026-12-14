# export_grid_search_table.py
# Đặt ở thư mục gốc của career-advisor-api, chạy:  python export_grid_search_table.py
#
# Mục đích: tạo số liệu cho "Bảng 3.5. Kết quả Grid Search – Top 5 tổ hợp trọng số".
# Script chạy lại Grid Search (dùng đúng hàm đã có trong app/services/grid_search.py),
# giữ lại TOÀN BỘ kết quả thay vì chỉ 10 dòng, rồi lấy Top 5 ở một giá trị K cố định.
#
# Đầu ra:
#   - In bảng Markdown ra màn hình
#   - app/data/table_3_5_grid_search_top5.csv   (Top 5, mở bằng Excel rồi dán vào Word)
#   - app/data/grid_search_all_results.csv      (toàn bộ tổ hợp, làm phụ lục)

import asyncio
import csv
import json
from pathlib import Path

from app.db.data_loader import load_eligible_majors
from app.services.riasec_matcher import build_major_riasec_map
from app.services.subject_calculator import build_combination_subject_map
from app.services.content_based import group_rows_by_major
from app.services.ground_truth import load_ground_truth
from app.services.evaluator import evaluate_single, evaluate_dataset
from app.services.grid_search import (
    ADMISSION_YEAR,
    GRID_RESULT_PATH,
    K_GRID,
    generate_weight_grid,
    score_majors_for_profile,
)

# ── Cấu hình ──────────────────────────────────────────────────
TARGET_K = 3   # K dùng để lập bảng (K tối ưu đã chọn)
TOP_N = 5      # số dòng của bảng

TABLE_CSV = Path("app/data/table_3_5_grid_search_top5.csv")
ALL_RESULTS_CSV = Path("app/data/grid_search_all_results.csv")


def sort_key(r: dict) -> tuple:
    # Xếp theo Combined; nếu bằng thì NDCG, rồi Precision, rồi α lớn hơn.
    # Cố định thứ tự này để kết quả lặp lại được.
    return (-r["combined"], -r["ndcg"], -r["precision"], -r["alpha"])


def metric_tuple(r: dict) -> tuple:
    return (r["combined"], r["ndcg"], r["precision"])


async def run_all() -> tuple[list[dict], int]:
    rows, major_riasec_map, combo_map = await asyncio.gather(
        load_eligible_majors(admission_year=ADMISSION_YEAR),
        build_major_riasec_map(),
        build_combination_subject_map(),
    )
    ground_truth = load_ground_truth()
    grouped = group_rows_by_major(rows)
    configs = generate_weight_grid()

    print(f"Ngành hợp lệ        : {len(grouped)}")
    print(f"Hồ sơ ground truth  : {len(ground_truth)}")
    print(f"Số bộ trọng số      : {len(configs)}")
    print(f"Các giá trị K       : {K_GRID}")
    print("Đang chạy Grid Search...")

    records: list[dict] = []

    for w in configs:
        recommendations = {
            p["student_id"]: score_majors_for_profile(
                profile=p,
                grouped=grouped,
                major_riasec_map=major_riasec_map,
                combo_map=combo_map,
                weights=w,
            )
            for p in ground_truth
        }

        for k in K_GRID:
            evals = [
                evaluate_single(
                    p["student_id"],
                    recommendations[p["student_id"]],
                    p["relevant_majors"],
                    k,
                )
                for p in ground_truth
            ]
            agg = evaluate_dataset(evals, k)

            records.append({
                "alpha": w.alpha,
                "beta": w.beta,
                "gamma": w.gamma,
                "delta": w.delta,
                "k": k,
                "precision": agg.mean_precision,
                "ndcg": agg.mean_ndcg,
                "combined": agg.mean_combined,
                "num_profiles": agg.num_profiles,
                "num_skipped": agg.num_skipped,
            })

    return records, len(ground_truth)


def write_csv(path: Path, header: list[str], lines: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig để Excel hiển thị đúng tiếng Việt
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(lines)


def main() -> None:
    records, total_profiles = asyncio.run(run_all())

    # ── Toàn bộ kết quả (phụ lục) ─────────────────────────────
    ordered_all = sorted(records, key=lambda r: (r["k"], *sort_key(r)))
    write_csv(
        ALL_RESULTS_CSV,
        ["K", "alpha", "beta", "gamma", "delta",
         "Precision", "NDCG", "Combined", "So_ho_so_danh_gia", "So_ho_so_bi_bo_qua"],
        [[r["k"], r["alpha"], r["beta"], r["gamma"], r["delta"],
          r["precision"], r["ndcg"], r["combined"],
          r["num_profiles"], r["num_skipped"]] for r in ordered_all],
    )

    # ── Bảng 3.5: Top N ở K cố định ───────────────────────────
    at_k = sorted((r for r in records if r["k"] == TARGET_K), key=sort_key)
    top = at_k[:TOP_N]

    print()
    print(f"Bảng 3.5. Top {TOP_N} tổ hợp trọng số (K = {TARGET_K})")
    print()
    print(f"| Hạng | α (RIASEC) | β (Subject) | γ (Safety) | δ (Geo) "
          f"| P@{TARGET_K} | NDCG@{TARGET_K} | Combined |")
    print("|------|-----------|-------------|------------|---------|------|---------|----------|")
    for i, r in enumerate(top, start=1):
        print(f"| {i} | {r['alpha']:.1f} | {r['beta']:.1f} | {r['gamma']:.1f} | {r['delta']:.1f} "
              f"| {r['precision']:.4f} | {r['ndcg']:.4f} | {r['combined']:.4f} |")

    write_csv(
        TABLE_CSV,
        ["Hang", "alpha (RIASEC)", "beta (Subject)", "gamma (Safety)", "delta (Geo)",
         f"P@{TARGET_K}", f"NDCG@{TARGET_K}", "Combined"],
        [[i, r["alpha"], r["beta"], r["gamma"], r["delta"],
          r["precision"], r["ndcg"], r["combined"]] for i, r in enumerate(top, start=1)],
    )

    # ── Thông tin cần ghi chú dưới bảng ───────────────────────
    evaluated = top[0]["num_profiles"] if top else 0
    skipped = top[0]["num_skipped"] if top else 0
    print()
    print("GHI CHÚ CHO CHÚ THÍCH BẢNG")
    print(f"- Hồ sơ sinh ra          : {total_profiles}")
    print(f"- Hồ sơ được đánh giá    : {evaluated} (bỏ qua {skipped} hồ sơ không có ngành phù hợp)")
    print(f"- Số bộ trọng số đã thử  : {len(at_k)} (mỗi trọng số ∈ [0.1, 0.7], tổng = 1.0, α ≥ β, δ ≤ β)")

    max_alpha = max(r["alpha"] for r in at_k) if at_k else 0
    if top and top[0]["alpha"] >= max_alpha:
        print(f"- LƯU Ý: bộ tốt nhất có α = {top[0]['alpha']:.1f}, là giá trị lớn nhất của lưới. "
              "Chưa thể kết luận α tối ưu thực sự lớn hơn hay nhỏ hơn mức này.")

    # Cảnh báo hoà điểm ở ranh giới Top N
    if len(at_k) > TOP_N and metric_tuple(at_k[TOP_N - 1]) == metric_tuple(at_k[TOP_N]):
        print(f"- CẢNH BÁO: hạng {TOP_N} và hạng {TOP_N + 1} hoà điểm. "
              "Thứ tự giữa hai dòng này do quy tắc phụ (NDCG, Precision, α), không do chất lượng khác nhau.")

    ties_first = sum(1 for r in at_k if metric_tuple(r) == metric_tuple(at_k[0])) if at_k else 0
    if ties_first > 1:
        print(f"- CẢNH BÁO: có {ties_first} bộ trọng số hoà điểm ở hạng 1.")

    # ── Điểm tốt nhất theo từng K (tham khảo) ─────────────────
    print()
    print("ĐIỂM COMBINED TỐT NHẤT THEO TỪNG K (tham khảo)")
    for k in K_GRID:
        best_k = min((r for r in records if r["k"] == k), key=sort_key)
        print(f"  K={k:<2} → Combined={best_k['combined']:.4f}  "
              f"(α={best_k['alpha']:.1f}, β={best_k['beta']:.1f}, "
              f"γ={best_k['gamma']:.1f}, δ={best_k['delta']:.1f})")
    print("  Lưu ý: P@K và NDCG@K phụ thuộc K nên không nên so sánh trực tiếp giữa các K.")

    # ── Đối chiếu với kết quả Grid Search đã lưu trước đó ─────
    if GRID_RESULT_PATH.exists():
        with open(GRID_RESULT_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)["best"]
        best_now = min(records, key=sort_key)
        same = abs(saved["mean_combined"] - best_now["combined"]) < 1e-4
        print()
        print("ĐỐI CHIẾU VỚI grid_search_result.json")
        print(f"  Đã lưu   : Combined={saved['mean_combined']:.4f} "
              f"(α={saved['alpha']}, β={saved['beta']}, γ={saved['gamma']}, δ={saved['delta']}, K={saved['k']})")
        print(f"  Chạy lại : Combined={best_now['combined']:.4f} "
              f"(α={best_now['alpha']}, β={best_now['beta']}, γ={best_now['gamma']}, δ={best_now['delta']}, K={best_now['k']})")
        print("  → Khớp." if same else
              "  → KHÔNG KHỚP. Có thể ground truth hoặc dữ liệu DB đã đổi sau lần chạy trước. "
              "Hãy dùng số liệu của lần chạy này cho cả Bảng 3.5 và các bảng liên quan.")

    print()
    print(f"Đã lưu: {TABLE_CSV}")
    print(f"Đã lưu: {ALL_RESULTS_CSV}")


if __name__ == "__main__":
    main()