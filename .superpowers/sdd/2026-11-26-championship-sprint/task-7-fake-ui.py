import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from playtest import ui

PAYLOAD = {
    "summary": "受控证据渲染验收：一条合法源码建议，两条非法建议。",
    "suggestions": [
        {
            "category": "UX",
            "problem": "重开入口可以更明显",
            "suggestion": "在游戏面板中突出重开按钮",
            "priority": "中",
            "evidence": {
                "type": "source",
                "path": "js/game_manager.js",
                "line_start": 9,
                "line_end": 9,
                "excerpt": '  this.inputManager.on("move", this.move.bind(this));',
            },
        },
        {
            "category": "代码",
            "problem": "UNVERIFIABLE_SHOULD_NOT_RENDER",
            "suggestion": "UNVERIFIABLE_SHOULD_NOT_RENDER",
            "priority": "高",
            "evidence": {
                "type": "source",
                "path": "js/game_manager.js",
                "line_start": 9,
                "line_end": 9,
                "excerpt": "UNVERIFIABLE_SHOULD_NOT_RENDER",
            },
        },
        {
            "category": "UX",
            "problem": "MISSING_EVIDENCE_SHOULD_NOT_RENDER",
            "suggestion": "MISSING_EVIDENCE_SHOULD_NOT_RENDER",
            "priority": "低",
        },
    ],
}


class FakeClient:
    cfg = SimpleNamespace(
        model="controlled-ui-fixture",
        available=lambda: True,
        reason_unavailable=lambda: "",
    )

    def complete(self, messages, force_json=False, max_tokens=None):
        return json.dumps(PAYLOAD, ensure_ascii=False)


ui._client = FakeClient()
ui.launch(server_name="127.0.0.1", server_port=17868)
