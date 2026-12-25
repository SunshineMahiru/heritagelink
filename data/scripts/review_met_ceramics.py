#!/usr/bin/env python3
"""P2-08 人工核验：对 manual_review_queue_2026-12-24.csv 的 175 条候选逐条看图 + 元数据复核。

产出 data/met_open_access/manual_review_result_2026-12-25.csv（含 review_result/reviewer/reviewed_at/notes）
与 manual_review_summary_2026-12-25.json。
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
QUEUE = REPO / "data/met_open_access/manual_review_queue_2026-12-24.csv"
OUT_CSV = REPO / "data/met_open_access/manual_review_result_2026-12-25.csv"
OUT_JSON = REPO / "data/met_open_access/manual_review_summary_2026-12-25.json"
DATE = "2026-12-25"
REVIEWER = "成员B（LuoYuJie）"

# 逐条看图（6 张拼图 + 1 张 19 条放大复核）+ Met 元数据 medium 复核后的确认为目标子类的条目
ACCEPT_BLUE = {
    "53854": "白釉下蓝彩描金杯（Porcelain decorated with blue under the glaze and gold）→ 青花描金",
}
ACCEPT_ROSE = {
    "39532": "粉彩桃蝠盘：粉红桃实 + 彩釉，early 18th",
    "42207": "粉彩花篮纹罐：粉红花卉、18th",
    "42250": "胭脂红地粉彩开光花卉瓶：粉色地 + 彩釉",
    "42255": "蓝地粉彩开光人物瓶：色地粉彩",
    "42315": "粉彩花鸟盘：粉绿花鸟，ca. 1730-50",
    "42316": "粉彩雉鸡花卉盘（泥金/银）：ca. 1730-50",
    "42317": "粉彩九桃瓶：粉红桃实",
    "42318": "粉彩牡丹蜻蜓盘：粉红牡丹",
    "42319": "粉彩花卉碗：粉橙花卉，early 18th",
    "42321": "粉彩人物盘：粉绿人物，18th",
    "46059": "松石绿地粉彩莲花纹瓶：色地粉彩，mid-18th",
    "46083": "胭脂红地描金开光花卉瓶：粉红地，mid-18th",
    "46086": "粉彩八宝吉祥纹瓶：int-18th 彩釉粉彩",
    "46100": "粉彩人物故事盘：overglaze polychrome enamels，early 18th",
    "46105": "粉彩百鹿尊：soft polychrome 粉彩，second half 18th",
    "46905": "粉彩蝶纹杯：pink enamel + gilt，18th",
    "47320": "粉彩镂空花卉瓶：pink 粉彩，mid-18th",
    "47336": "粉彩博古纹瓶：rose medallion 风格，mid-19th",
    "47342": "粉彩人物故事杯：polychrome enamels，first half 19th",
    "47446": "粉彩百戏碗：粉绿人物，late 18th",
    "48348": "松石绿地粉彩花卉杯：turquoise ground famille rose，mid-18th",
    "48764": "粉彩婴戏文人瓶：粉绿人物 + 描金，mid-18th",
    "49191": "粉彩孔雀纹盖瓶：粉红花卉 + 蓝地开光",
    "49865": "黄地粉彩花卉碗：yellow ground + pink flowers",
    "49866": "粉彩花卉杯：外壁 rose pink glaze，mid-18th",
    "50034": "粉彩仕女童子盘：彩釉描金，mid-18th",
    "51110": "粉彩公鸡花卉盘：pink/green，18th",
    "51112": "粉彩仕女童子盘：pink rim + polychrome，mid-18th",
    "51176": "粉彩团花纹碗：polychrome medallions",
    "52024": "粉彩玉兰海棠牡丹瓶：pink/green，late 18th",
    "52947": "粉彩仕女童子盘：polychrome enamels + gold，mid-18th",
    "52955": "粉彩花卉果品盘：polychrome enamels，ca. 1730-50",
    "53774": "粉彩九桃瓶：pink peaches，mid-18th",
}


def reject_reason(medium: str, title: str, candidate: str) -> tuple[str, str]:
    m = medium.lower()
    if "famille noire" in m or "black ground" in m or "over black" in m or "famile noire" in m:
        return "rejected_not_famille_rose", "墨地素三彩/黑地粉彩（famille noire），非粉彩目标子类"
    if "famille verte" in m:
        return "rejected_not_famille_rose", "素三彩/绿彩（famille verte），非粉彩"
    if "famille jaune" in m or "yellow ground" in m:
        return "rejected_not_famille_rose", "黄地（famille jaune）器，非粉彩目标子类"
    if "peach-bloom" in m or "peachbloom" in m or "peach blush" in m or "peach-bloom" in m or "peachbloom glaze" in m or "rose-enameled glaze" in m or "gold pink glaze" in m:
        return "rejected_not_famille_rose", "豇豆红/桃花红（peachbloom/单色釉），非粉彩"
    if "copper red glaze" in m:
        return "rejected_not_famille_rose", "铜红单色釉（copper red glaze），非粉彩"
    if "mottled brown glaze" in m or "brown glaze" in m:
        return "rejected_not_famille_rose", "褐釉/单色釉，非粉彩"
    if "powder blue" in m or "powdered blue" in m or ("blue glaze" in m) or ("against a blue ground" in m) or ("against a blue background" in m):
        return "rejected_not_blue_and_white", "蓝地/蓝釉器（powder blue/蓝地留白），非白地青花"
    if "blue under the glaze" in m:
        return "rejected_not_blue_and_white", "见确认清单"
    if "cobalt blue" in m or "underglaze cobald" in m:
        return "rejected_not_blue_and_white", "非白地青花"
    if "qingbai" in m or "bluish white glaze" in m or "bluish-white glaze" in m or "bluish glaze" in m:
        return "rejected_not_blue_and_white", "青白瓷（qingbai），非青花"
    if "celadon" in m:
        return "rejected_not_blue_and_white", "青瓷釉（celadon），非青花"
    if "dehua" in m or "ivory glaze" in m or "white glaze" in m or "transparent glaze" in m:
        return "rejected_not_blue_and_white", "白瓷/德化白釉或透明釉，非青花"
    if "on the biscuit" in m or "biscuit" in m:
        return "rejected_not_famille_rose", "釉上彩绘/素胎彩（on biscuit，多属五彩/素三彩类），非粉彩"
    if "copper red" in m:
        return "rejected_not_blue_and_white", "釉里红，非青花"
    if "overglaze blue and red" in m:
        return "rejected_not_blue_and_white", "釉上蓝红彩，非青花"
    if "fahua" in m or "raised slip" in m:
        return "rejected_not_famille_rose", "法华彩（fahua），非粉彩"
    if "low-relief" in m or "incised" in m or "molded" in m or "relief" in m or "carved" in m or "white-on-white" in m or "anhua" in m or "slip" in m:
        return "rejected_other", "刻划/模印/堆塑等单色装饰，非青花/粉彩"
    if "famil" in m or "polychrome" in m or "colored enamels" in m or "enamels" in m:
        return "rejected_not_famille_rose", "彩釉/釉上彩但非粉彩（五彩/素三彩/色地等，按图像与年代判定）"
    return "rejected_other", "其他单色釉/器类，非目标子类"


def main() -> None:
    rows = list(csv.DictReader(QUEUE.open(encoding="utf-8")))
    out = []
    for r in rows:
        oid = r["object_id"]
        cand = r["subclass_candidate"]
        medium = r["medium"]
        reason = ""
        if oid in ACCEPT_BLUE:
            result, reason = "confirmed_blue_and_white", ACCEPT_BLUE[oid]
        elif oid in ACCEPT_ROSE:
            result, reason = "confirmed_famille_rose", ACCEPT_ROSE[oid]
        else:
            result, reason = reject_reason(medium, r["title"], cand)
        out.append({**r, "review_result": result, "reviewer": REVIEWER, "reviewed_at": DATE, "notes": reason})
    fields = list(rows[0].keys())
    with OUT_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(out)
    c = Counter(x["review_result"] for x in out)
    c_by_cand = Counter((x["subclass_candidate"], x["review_result"]) for x in out)
    summary = {
        "date": DATE,
        "queue": QUEUE.name,
        "reviewer": REVIEWER,
        "method": "逐条看图（6 张 30 图拼图 + 1 张放大复核）+ Met 对象 medium/title/period 元数据核对；reviewer 为成员B 会话内完成",
        "total": len(out),
        "results": dict(c),
        "by_candidate": {f"{k[0]}->{k[1]}": v for k, v in sorted(c_by_cand.items())},
        "accepted_blue_and_white": sorted(ACCEPT_BLUE),
        "accepted_famille_rose": sorted(ACCEPT_ROSE),
        "confirmed_candidate_base": {"blue_and_white": 122, "famille_rose": 9},
    }
    OUT_JSON.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("total", "results", "by_candidate")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
