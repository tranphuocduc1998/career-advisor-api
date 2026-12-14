# evaluate_extended.py
# Đặt ở thư mục gốc của career-advisor-api (cùng chỗ với evaluate_all_baselines.py).
#
# Chạy:
#   python evaluate_extended.py --data app/data/ground_truth_real.json --k 3 --runs 100 --tag semi_real
#
# Script này BỔ SUNG cho evaluate_all_baselines.py, không thay thế. Nó thêm:
#   1. Baseline "gợi ý cố định" (ai cũng nhận cùng danh sách ngành phổ biến nhất)
#   2. Hit@K và Recall@K bên cạnh Precision@K và NDCG@K
#   3. B1 Random chạy nhiều lần, báo trung bình và độ lệch chuẩn
#   4. Kết quả theo từng mã Holland, và so sánh thắng/hoà/thua ở mức mã Holland
#   5. Các chẩn đoán về bộ nhãn (nhãn có phụ thuộc vào mã Holland không, trần của chỉ số)
#
# Script chỉ ĐỌC dữ liệu; ghi kết quả ra app/data/evaluation_extended_<tag>.json và .csv

import argparse
import asyncio
import csv
import json
import random
import statistics as st
from collections import Counter, defaultdict
from pathlib import Path

from app.db.data_loader import load_eligible_majors
from app.services.riasec_matcher import build_major_riasec_map
from app.services.subject_calculator import build_combination_subject_map
from app.services.content_based import group_rows_by_major
from app.services.proposed_method import get_optimal_weights
from app.services.evaluator import precision_at_k, ndcg_at_k

# Dùng lại đúng các hàm gợi ý của script đánh giá cũ để kết quả nhất quán
from evaluate_all_baselines import (
    ADMISSION_YEAR,
    recommend_random,
    recommend_content_based,
    recommend_hybrid,
)

METRICS = ["precision", "ndcg", "hit", "recall", "underfilled"]

METHODS = [
    ("B1_Random", "B1  Random (TB nhiều lần)"),
    ("Popularity", "Gợi ý cố định phổ biến nhất"),
    ("B2_ContentBased", "B2  Content-Based (Holland)"),
    ("B3_HybridFixed", "B3  Hybrid trọng số cố định"),
    ("B4_Proposed", "B4  Proposed (trọng số tối ưu)"),
]

# Các cặp so sánh thắng/hoà/thua ở mức mã Holland (theo Precision@K)
COMPARISONS = [
    ("B4_Proposed", "B2_ContentBased"),
    ("B4_Proposed", "B3_HybridFixed"),
    ("B4_Proposed", "Popularity"),
    ("B2_ContentBased", "Popularity"),
]

EPS = 1e-9


def mean(values) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def metrics_for(recommended: list[str], relevant: list[str], k: int) -> dict:
    """Các chỉ số của 1 hồ sơ. Precision và NDCG dùng đúng hàm của evaluator.py."""
    rel = set(relevant)
    top = recommended[:k]
    hits = sum(1 for code in top if code in rel)
    return {
        "precision": precision_at_k(recommended, relevant, k),
        "ndcg": ndcg_at_k(recommended, relevant, k),
        "hit": 1.0 if hits > 0 else 0.0,            # có ít nhất 1 ngành đúng trong top K
        "recall": hits / len(rel) if rel else 0.0,   # tỷ lệ nhãn được tìm thấy
        "underfilled": 1.0 if len(top) < k else 0.0, # hồ sơ nhận ít hơn K gợi ý
    }


def mean_metrics(per_profile: list[dict]) -> dict:
    return {key: mean(m[key] for m in per_profile) for key in METRICS}


async def run(args: argparse.Namespace) -> None:
    k = args.k
    tag = args.tag or Path(args.data).stem
    random.seed(args.seed)

    # ── Dữ liệu ───────────────────────────────────────────────
    all_profiles = json.loads(Path(args.data).read_text(encoding="utf-8"))
    profiles = [p for p in all_profiles if p.get("relevant_majors")]
    skipped = len(all_profiles) - len(profiles)

    rows, major_riasec_map, combo_map = await asyncio.gather(
        load_eligible_majors(admission_year=ADMISSION_YEAR),
        build_major_riasec_map(),
        build_combination_subject_map(),
    )
    grouped = group_rows_by_major(rows)
    all_major_ids = list(grouped.keys())
    major_id_to_code = {mid: rs[0]["major_code"] for mid, rs in grouped.items()}
    candidate_codes = sorted(set(major_id_to_code.values()))
    candidate_set = set(candidate_codes)

    raw_b4 = get_optimal_weights()
    weights_b3 = {"alpha": 0.40, "beta": 0.25, "gamma": 0.25}
    weights_b4 = {"alpha": raw_b4["alpha"], "beta": raw_b4["beta"], "gamma": raw_b4["gamma"]}

    n = len(profiles)
    codes_of = [p["top_code"] for p in profiles]
    by_code_idx: dict[str, list[int]] = defaultdict(list)
    for i, code in enumerate(codes_of):
        by_code_idx[code].append(i)

    # ── Chẩn đoán bộ nhãn ─────────────────────────────────────
    label_sets = [frozenset(p["relevant_majors"]) for p in profiles]
    in_cand = [len(set(p["relevant_majors"]) & candidate_set) for p in profiles]
    total_labels = sum(len(p["relevant_majors"]) for p in profiles)
    ceiling_p = mean(min(k, c) / k for c in in_cand)
    ceiling_r = mean(
        min(k, c) / len(p["relevant_majors"]) for c, p in zip(in_cand, profiles)
    )
    codes_identical = sum(
        1 for idxs in by_code_idx.values() if len({label_sets[i] for i in idxs}) == 1
    )

    # ── Gợi ý cố định: đếm nhãn của các hồ sơ KHÁC (loại chính hồ sơ đang xét) ──
    global_freq = Counter(c for p in profiles for c in p["relevant_majors"])

    def popularity_recommend(profile: dict) -> list[str]:
        own = Counter(profile["relevant_majors"])
        scored = [
            (code, global_freq[code] - own.get(code, 0))
            for code in global_freq
            if code in candidate_set          # chỉ gợi ý ngành có trong hệ thống
        ]
        scored.sort(key=lambda x: (-x[1], x[0]))
        return [code for code, _ in scored[:k]]

    # ── Các phương pháp xác định ──────────────────────────────
    per_profile: dict[str, list[dict]] = {name: [] for name, _ in METHODS}

    for p in profiles:
        code, scores, rel = p["top_code"], p["scores"], p["relevant_majors"]

        rec = {
            "Popularity": popularity_recommend(p),
            "B2_ContentBased": recommend_content_based(
                top_code=code, major_ids=all_major_ids, major_codes=major_id_to_code,
                major_riasec_map=major_riasec_map, top_n=k,
            ),
            "B3_HybridFixed": recommend_hybrid(
                top_code=code, student_scores=scores, grouped=grouped,
                major_riasec_map=major_riasec_map, combo_map=combo_map,
                weights=weights_b3, top_n=k,
            ),
            "B4_Proposed": recommend_hybrid(
                top_code=code, student_scores=scores, grouped=grouped,
                major_riasec_map=major_riasec_map, combo_map=combo_map,
                weights=weights_b4, top_n=k,
            ),
        }
        for name, recommended in rec.items():
            per_profile[name].append(metrics_for(recommended, rel, k))

    # ── B1 Random: chạy nhiều lần, lấy trung bình ─────────────
    acc = [defaultdict(float) for _ in profiles]
    run_means = {key: [] for key in METRICS}
    for _ in range(args.runs):
        this_run = []
        for i, p in enumerate(profiles):
            m = metrics_for(recommend_random(candidate_codes, k), p["relevant_majors"], k)
            this_run.append(m)
            for key in METRICS:
                acc[i][key] += m[key] / args.runs
        for key in METRICS:
            run_means[key].append(mean(m[key] for m in this_run))
    per_profile["B1_Random"] = [dict(a) for a in acc]
    random_sd = {
        key: (st.stdev(vals) if len(vals) > 1 else 0.0) for key, vals in run_means.items()
    }

    # ── Tổng hợp ──────────────────────────────────────────────
    overall = {name: mean_metrics(per_profile[name]) for name, _ in METHODS}

    by_code = {
        name: {
            code: mean_metrics([per_profile[name][i] for i in idxs])
            for code, idxs in by_code_idx.items()
        }
        for name, _ in METHODS
    }
    macro = {
        name: {key: mean(by_code[name][c][key] for c in by_code[name]) for key in METRICS}
        for name, _ in METHODS
    }

    wtl: dict[str, dict] = {}
    for a, b in COMPARISONS:
        win = tie = loss = 0
        for code in by_code_idx:
            diff = by_code[a][code]["precision"] - by_code[b][code]["precision"]
            if diff > EPS:
                win += 1
            elif diff < -EPS:
                loss += 1
            else:
                tie += 1
        wtl[f"{a}_vs_{b}"] = {"win": win, "tie": tie, "loss": loss}

    # ── In kết quả ────────────────────────────────────────────
    label = dict(METHODS)
    line = "=" * 82

    def print_table(title: str, table: dict) -> None:
        print(title)
        print(f"{'Phương pháp':<34}{f'P@{k}':>8}{f'NDCG@{k}':>10}{f'Hit@{k}':>9}"
              f"{f'Recall@{k}':>11}{'Thiếu gợi ý':>12}")
        for name, _ in METHODS:
            m = table[name]
            print(f"{label[name]:<34}{m['precision']:>8.4f}{m['ndcg']:>10.4f}{m['hit']:>9.4f}"
                  f"{m['recall']:>11.4f}{100 * m['underfilled']:>11.1f}%")

    print(line)
    print(f"ĐÁNH GIÁ BỔ SUNG | file: {args.data} | K = {k}")
    print(line)
    print(f"Hồ sơ đánh giá            : {n}" + (f" (bỏ qua {skipped} hồ sơ không có nhãn)" if skipped else ""))
    print(f"Số mã Holland khác nhau   : {len(by_code_idx)}")
    print(f"Số bộ nhãn khác nhau      : {len(set(label_sets))}")
    print(f"Số ngành ứng viên (CSDL)  : {len(candidate_codes)}  (năm {ADMISSION_YEAR})")
    print(f"Nhãn nằm trong ứng viên   : {sum(in_cand)}/{total_labels} "
          f"({100 * sum(in_cand) / total_labels:.1f}%)")
    print(f"Trần lý thuyết            : P@{k} = {ceiling_p:.4f} | Recall@{k} = {ceiling_r:.4f}")
    print(f"Mã Holland có nhãn giống hệt giữa mọi hồ sơ cùng mã: {codes_identical}/{len(by_code_idx)}")
    print(f"B1 Random: {args.runs} lần, độ lệch chuẩn P@{k} = {random_sd['precision']:.4f}, "
          f"Hit@{k} = {random_sd['hit']:.4f}")
    print()
    print_table(f"A. THEO TỪNG HỒ SƠ (trung bình trên {n} hồ sơ)", overall)
    print()
    print_table(f"B. THEO TỪNG MÃ HOLLAND (trung bình trên {len(by_code_idx)} mã, mỗi mã 1 phiếu)", macro)
    print()
    print(f"C. THẮNG / HOÀ / THUA THEO MÃ HOLLAND (Precision@{k}, {len(by_code_idx)} mã)")
    for pair, r in wtl.items():
        a, b = pair.split("_vs_")
        print(f"   {label[a].split('(')[0].strip():<30} so với {label[b].split('(')[0].strip():<30}"
              f" thắng {r['win']:>2} | hoà {r['tie']:>2} | thua {r['loss']:>2}")

    print()
    print("LƯU Ý KHI ĐỌC KẾT QUẢ")
    best_main = max(
        ("B2_ContentBased", "B3_HybridFixed", "B4_Proposed"),
        key=lambda nm: overall[nm]["precision"],
    )
    if overall["Popularity"]["precision"] >= overall[best_main]["precision"]:
        print(f"  ! Theo từng hồ sơ (bảng A), gợi ý cố định (P@{k} = {overall['Popularity']['precision']:.4f}) "
              f"không thấp hơn phương pháp tốt nhất ({label[best_main].split('(')[0].strip()}: "
              f"{overall[best_main]['precision']:.4f}).")
        print("    Bộ nhãn bị chi phối bởi vài ngành phổ biến ở các mã Holland đông hồ sơ.")
        print("    Hãy đối chiếu với bảng B (mỗi mã Holland một phiếu), kết luận có thể khác.")
    if len(by_code_idx) < n:
        print(f"  ! Chỉ có {len(by_code_idx)} mã Holland cho {n} hồ sơ: các hồ sơ cùng mã là bản lặp.")
        print(f"    Cỡ mẫu độc lập gần với {len(by_code_idx)} hơn là {n}; ưu tiên đọc bảng B và C.")
    if codes_identical == len(by_code_idx):
        print("  ! Mọi hồ sơ cùng mã Holland có nhãn giống hệt nhau: nhãn chỉ phụ thuộc vào mã Holland.")
        print("    Điểm số chỉ ảnh hưởng gián tiếp (nếu mã được suy ra từ điểm). Bộ này không kiểm chứng")
        print("    được tác dụng riêng của điểm môn và điểm chuẩn trong việc chọn ngành.")
    if sum(in_cand) < total_labels:
        print(f"  ! {total_labels - sum(in_cand)} nhãn nằm ngoài tập ngành ứng viên: không phương pháp nào gợi ý được.")

    # ── Lưu kết quả ───────────────────────────────────────────
    out_dir = Path("app/data")
    out_dir.mkdir(parents=True, exist_ok=True)

    result = {
        "data_file": args.data,
        "k": k,
        "random_runs": args.runs,
        "seed": args.seed,
        "meta": {
            "num_profiles": n,
            "num_skipped": skipped,
            "num_holland_codes": len(by_code_idx),
            "num_distinct_label_sets": len(set(label_sets)),
            "num_candidate_majors": len(candidate_codes),
            "labels_in_candidates": sum(in_cand),
            "total_labels": total_labels,
            "ceiling_precision": round(ceiling_p, 4),
            "ceiling_recall": round(ceiling_r, 4),
        },
        "random_sd": {key: round(v, 4) for key, v in random_sd.items()},
        "overall_per_profile": overall,
        "macro_per_holland_code": macro,
        "win_tie_loss_by_code": wtl,
        "by_code": by_code,
    }
    json_path = out_dir / f"evaluation_extended_{tag}.json"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = out_dir / f"evaluation_extended_{tag}_by_code.csv"
    header = ["Ma_Holland", "So_ho_so"]
    for name, _ in METHODS:
        header += [f"{name}_P@{k}", f"{name}_NDCG@{k}", f"{name}_Hit@{k}", f"{name}_Recall@{k}"]
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for code, idxs in sorted(by_code_idx.items(), key=lambda kv: -len(kv[1])):
            row = [code, len(idxs)]
            for name, _ in METHODS:
                m = by_code[name][code]
                row += [round(m["precision"], 4), round(m["ndcg"], 4),
                        round(m["hit"], 4), round(m["recall"], 4)]
            writer.writerow(row)

    print()
    print(f"Đã lưu: {json_path}")
    print(f"Đã lưu: {csv_path}")
    print(line)


def main() -> None:
    parser = argparse.ArgumentParser(description="Đánh giá bổ sung cho 4 baseline")
    parser.add_argument("--data", required=True, help="Đường dẫn file ground truth (JSON)")
    parser.add_argument("--k", type=int, default=3, help="Ngưỡng K (mặc định 3)")
    parser.add_argument("--runs", type=int, default=100, help="Số lần chạy B1 Random")
    parser.add_argument("--seed", type=int, default=42, help="Seed cho B1 Random")
    parser.add_argument("--tag", default=None, help="Hậu tố tên file kết quả")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()