# plot_comparison.py

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

# ── Số liệu thực tế ──────────────────────────────────────
baselines = [
    "B1\nRandom",
    "B2\nContent-Based",
    "B3\nHybrid\nFixed",
    "B4\nProposed\nMethod",
]

precision = [0.1083, 0.6667, 0.7167, 0.7833]
ndcg      = [0.1276, 0.8538, 0.9134, 0.9980]
combined  = [0.1180, 0.7602, 0.8150, 0.8907]

x = np.arange(len(baselines))
width = 0.26

# ── Màu sắc ──────────────────────────────────────────────
COLOR_P   = "#4C72B0"   # Xanh dương — Precision
COLOR_N   = "#55A868"   # Xanh lá    — NDCG
COLOR_C   = "#C44E52"   # Đỏ         — Combined
COLOR_B4  = "#FFD700"   # Vàng       — Highlight B4

fig, axes = plt.subplots(1, 2, figsize=(14, 6))
fig.suptitle(
    "So sánh hiệu quả 4 phương pháp tại K=3\n"
    "(50 hồ sơ học sinh | Năm tuyển sinh 2026)",
    fontsize=13,
    fontweight="bold",
    y=0.98,
)

# ── Biểu đồ 1: Grouped Bar Chart ─────────────────────────
ax1 = axes[0]

bars_p = ax1.bar(x - width, precision, width, label="Precision@3",
                 color=COLOR_P, alpha=0.85, edgecolor="white")
bars_n = ax1.bar(x,          ndcg,      width, label="NDCG@3",
                 color=COLOR_N, alpha=0.85, edgecolor="white")
bars_c = ax1.bar(x + width,  combined,  width, label="Combined",
                 color=COLOR_C, alpha=0.85, edgecolor="white")

# Highlight B4
for bars in [bars_p, bars_n, bars_c]:
    bars[-1].set_edgecolor(COLOR_B4)
    bars[-1].set_linewidth(2.5)

# Nhãn giá trị trên mỗi cột
def add_labels(bars, ax, fmt="{:.4f}"):
    for bar in bars:
        height = bar.get_height()
        ax.annotate(
            fmt.format(height),
            xy=(bar.get_x() + bar.get_width() / 2, height),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=7,
            rotation=0,
        )

add_labels(bars_p, ax1)
add_labels(bars_n, ax1)
add_labels(bars_c, ax1)

ax1.set_xticks(x)
ax1.set_xticklabels(baselines, fontsize=9)
ax1.set_ylim(0, 1.15)
ax1.set_ylabel("Điểm đánh giá", fontsize=10)
ax1.set_title("(a) So sánh theo từng metric", fontsize=11)
ax1.legend(fontsize=9, loc="upper left")
ax1.grid(axis="y", linestyle="--", alpha=0.5)
ax1.spines[["top", "right"]].set_visible(False)

# Vùng highlight B4
ax1.axvspan(2.6, 3.6, alpha=0.06, color=COLOR_B4, label="_nolegend_")
ax1.text(3.0, 1.08, "★ B4", ha="center", fontsize=9,
         color="#B8860B", fontweight="bold")

# ── Biểu đồ 2: Line Chart — xu hướng cải tiến ───────────
ax2 = axes[1]

ax2.plot(baselines, precision, "o-", color=COLOR_P,
         linewidth=2, markersize=7, label="Precision@3")
ax2.plot(baselines, ndcg,      "s-", color=COLOR_N,
         linewidth=2, markersize=7, label="NDCG@3")
ax2.plot(baselines, combined,  "^-", color=COLOR_C,
         linewidth=2, markersize=7, label="Combined")

# Điểm B4 nổi bật
for val, color in zip(
    [precision[-1], ndcg[-1], combined[-1]],
    [COLOR_P, COLOR_N, COLOR_C]
):
    ax2.annotate(
        f"{val:.4f}",
        xy=(3, val),
        xytext=(10, 0),
        textcoords="offset points",
        fontsize=8,
        color=color,
        fontweight="bold",
    )

# Cải tiến B4 vs B3
ax2.annotate(
    "+9.29% P@3\n+9.26% NDCG",
    xy=(3, combined[-1]),
    xytext=(-80, 20),
    textcoords="offset points",
    fontsize=8,
    color="#B8860B",
    fontweight="bold",
    arrowprops=dict(arrowstyle="->", color="#B8860B", lw=1.5),
)

ax2.set_ylim(0, 1.15)
ax2.set_ylabel("Điểm đánh giá", fontsize=10)
ax2.set_title("(b) Xu hướng cải tiến qua các baseline", fontsize=11)
ax2.legend(fontsize=9, loc="upper left")
ax2.grid(linestyle="--", alpha=0.5)
ax2.spines[["top", "right"]].set_visible(False)

plt.tight_layout()
plt.savefig("figure/figure3_comparison.png", dpi=300, bbox_inches="tight")
plt.show()
print("✅ Đã lưu: figure3_comparison.png")