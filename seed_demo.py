"""一键灌入演示数据：让评审无需 API key 也能看到完整效果。

用法（在项目根目录）：
    python seed_demo.py
之后启动服务，打开「决策档案」「后悔画像」即可看到 4 条演示决策。

说明：
- demo_seed.json 是用真实 DeepSeek API 跑出来的完整结果（含独白/雷达/行业情报/建议）。
- 其中 3 条为「已应验」（填了真实后悔分），1 条为「待应验」，画像因此有真实数据。
- 此脚本不联网、不调用 API，任何人 clone 后都能一键体验。
"""

import json
import os

import db

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    db.init()
    with open(os.path.join(HERE, "demo_seed.json"), encoding="utf-8") as f:
        seed = json.load(f)

    db.clear_all()
    if seed.get("user_profile"):
        db.save_user_profile(seed["user_profile"])
    for d in seed.get("decisions", []):
        db.insert_decision_raw(d)

    n = len(seed.get("decisions", []))
    print(f"✅ 已灌入演示数据：{n} 条决策 + 个人信息")
    print("   启动服务后，点「📁 决策档案」查看完整结果，点「🧬 后悔画像」查看个人后悔指纹。")


if __name__ == "__main__":
    main()
