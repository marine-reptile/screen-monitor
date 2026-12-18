"""Rule editor dialog, independent of main-window navigation and services."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QVBoxLayout

from sut.screen_config import ContentRule
from .layout_helpers import label
from .display_labels import CATEGORY_LABELS, FIELD_LABELS


class RuleDialog(QDialog):
    def __init__(self, rule: ContentRule | None = None, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.setWindowTitle("编辑提醒规则" if rule else "添加提醒规则")
        self.setMinimumWidth(470)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        form = QFormLayout()
        form.setSpacing(14)
        self.name_input = QLineEdit(rule.name if rule else "")
        self.name_input.setPlaceholderText("例如：项目文档")
        self.category_input = QComboBox()
        for key in ("productive", "distraction", "blocked"):
            self.category_input.addItem(CATEGORY_LABELS[key], key)
        self.field_input = QComboBox()
        for key, value in FIELD_LABELS.items():
            self.field_input.addItem(value, key)
        self.pattern_input = QLineEdit(rule.pattern if rule else "")
        self.pattern_input.setPlaceholderText("输入要包含的文字，不需要正则表达式")
        self.enabled_input = QCheckBox("启用此规则")
        self.enabled_input.setChecked(rule.enabled if rule else True)
        if rule:
            self.category_input.setCurrentIndex(self.category_input.findData(rule.category))
            self.field_input.setCurrentIndex(self.field_input.findData(rule.field))
        form.addRow("规则名称", self.name_input)
        form.addRow("内容分类", self.category_input)
        form.addRow("匹配位置", self.field_input)
        form.addRow("包含文字", self.pattern_input)
        self.behavior = QLineEdit(rule.behavior if rule else "")
        self.topic = QLineEdit(rule.topic if rule else "")
        self.behavior.setPlaceholderText("如 学习研究，留空自动识别")
        self.topic.setPlaceholderText("如 线性代数，留空自动识别")
        form.addRow("行为大类", self.behavior)
        form.addRow("具体主题", self.topic)
        form.addRow("", self.enabled_input)
        layout.addLayout(form)
        layout.addWidget(label("按包含文字匹配，忽略大小写。禁止类优先；没有命中的内容保持未分类。"))
        self.error_label = label("")
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存规则")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.result_rule: ContentRule | None = None

    def _accept(self) -> None:
        if not self.name_input.text().strip() or not self.pattern_input.text().strip():
            self.error_label.setText("请填写规则名称和包含文字。")
            return
        values = dict(name=self.name_input.text().strip(), category=self.category_input.currentData(),
                      field=self.field_input.currentData(), pattern=self.pattern_input.text().strip(),
                      enabled=self.enabled_input.isChecked(), behavior=self.behavior.text().strip(),
                      topic=self.topic.text().strip())
        if self.rule:
            values["id"] = self.rule.id
        try:
            self.result_rule = ContentRule(**values)
        except ValueError as exc:
            self.error_label.setText(f"规则无效：{exc}")
            return
        self.accept()
