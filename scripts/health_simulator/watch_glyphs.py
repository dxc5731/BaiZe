"""Print the UTF-8 font subset for the built-in ESP32 routes and watch simulator."""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALGORITHM = ROOT / "ai-workflows/algorithm-collab"
APP = ROOT / "backend/app"
SOURCES = (
    ALGORITHM / "intervention_kernel/context_router.py",
    ALGORITHM / "intervention_kernel/moments.py",
    ALGORITHM / "intervention_kernel/habit_matcher.py",
    ALGORITHM / "shared/intervention_models.py",
    APP / "services/health/events.py",
)


def glyphs():
    # AST constants include the fixed text fragments inside formatted strings.
    texts = ["待机运动免打扰屏翻页确认取消联网失败正在连接重新连接返回白泽"]
    for path in SOURCES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.append(node.value)
    # Include the initial watch face and browser-generated states, not user captions.
    html = (APP / "watch_stage/index.html").read_text(encoding="utf-8")
    texts.append(html.split('class="lab"', 1)[1].split("</section>", 1)[0])
    script = (APP / "watch_stage/stage.js").read_text(encoding="utf-8")
    texts.extend(re.findall(r'"([^"\n]*)"', script))
    han = sorted(set(re.findall(r"[\u4e00-\u9fff]", "".join(texts))) - {"鿿"})
    return {
        "han": "".join(han),
        "punctuation": "，。！？、：；（）【】·",
        "ascii": "".join(map(chr, range(32, 127))),
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for name, value in glyphs().items():
        print(f"{name} ({len(value)})")
        print(value)
