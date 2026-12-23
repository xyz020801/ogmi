"""Same hover help in the bubble and in the material preview."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox

_HINTS = {
    "smart": "Gemini 按需查阅本窗材料，无需本机小模型预判。\n可看到 Codex 结论，可手选本话题的私聊。",
    "blind": "只提供用户需求、观点和客观证据。\n隔离 Codex 结论及之前的 Gemini 讨论。",
    "audit": "先保存 Gemini 的独立判断，再阅读 Codex 结论。\n对照双方观点，分析分歧和证据缺口。",
    "auto": "首次提供近期摘要，之后优先补充本窗变化。\n长回复可能被截短。",
    "latest": "仅带入 Codex 最近一次完成的正式回答。\n适合快速复核刚才的结论。",
    "recent": "带入最近几轮问答和连续纠偏。\n默认 3 轮，可在旁边调整轮数。",
    "plan": "汇集历次需求、纠偏、早期方案摘录和最新问答。\n适合回顾一个方案如何形成。",
    "full": "按有效分支带入用户提问、划词选段、评论和正式回答。\n长对话分卷提供，工具日志另计。",
    "custom": "自行勾选问答、添加项目文件或编辑摘录。\n确认预览后再发送。",
    "none": "只发送输入框里的文字，不附加本窗材料。\n使用新的独立会话。",
}


class ScopeBox(QComboBox):
    def __init__(self, choices):
        super().__init__()
        for key, name in choices.items():
            self.addItem(name, key)
            self.setItemData(self.count() - 1, _HINTS[key], Qt.ToolTipRole)
        self.currentIndexChanged.connect(self.refresh_hint)
        self.refresh_hint()

    def refresh_hint(self):
        self.setToolTip(self.currentData(Qt.ToolTipRole) or "")
