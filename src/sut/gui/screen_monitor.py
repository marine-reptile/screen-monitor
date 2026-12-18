"""Screen activity, reminder rules, reports and monitoring settings."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from sut.time_utils import start_of_local_date
from sut.reports.activity import range_name

from PySide6.QtCore import QDate, QTime, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTimeEdit, QVBoxLayout, QWidget, QTabWidget,
)

from .display_labels import CATEGORY_LABELS, FIELD_LABELS
from .formatting import format_duration
from .layout_helpers import label, button, section, card_layout
from .offline_browser import ReportBrowser
from .rule_dialog import RuleDialog
from .timeline import TimelinePanel
from .widgets import MetricCard


class ScreenMonitorPanel(QWidget):
    refresh_requested = Signal()

    def __init__(self, service, notify):
        super().__init__()
        self.service = service
        self.notify = notify
        self._snapshot = {}
        self._alert_box = None
        self._alert_tokens = set()
        self._episode = 0
        self._pending_reports = set()
        self._rules = [rule.model_copy(deep=True) for rule in service.config.rules]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 12)
        self.sections = QTabWidget()
        layout.addWidget(self.sections)
        self._build_overview()
        self._build_rules()
        self._build_reports()
        self._build_settings()
        self.sections.currentChanged.connect(lambda _index: self.activate())

    def activate(self):
        if self.sections.currentWidget() is self.reports_page:
            self.refresh_reports()
            if hasattr(self.service, "request_timeline"):
                self.timeline_panel.reload()

    def shutdown(self):
        if self._alert_box is not None:
            self._alert_box.close()

    def _build_overview(self) -> None:
        page, layout = section("屏幕监控", "按行为和主题回顾今天。分类来自本地线索，可在提醒规则中修正。")
        line = QHBoxLayout()
        self.collection_status = label("正在连接…", "statusPill")
        line.addWidget(self.collection_status)
        line.addStretch()
        self.pause_button = button("暂停采集", self.toggle_pause)
        line.addWidget(self.pause_button)
        layout.addLayout(line)
        cards = QHBoxLayout()
        cards.setSpacing(14)
        self.total_card = MetricCard("今日累计", detail="前台应用使用时长")
        self.current_card = MetricCard("当前应用", detail="等待活动窗口")
        self.episode_card = MetricCard("本次连续", detail="未分类")
        for card in (self.total_card, self.current_card, self.episode_card):
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        panel, panel_layout = card_layout()
        header = QHBoxLayout()
        header.addWidget(label("今日分布", "sectionTitle"))
        header.addStretch()
        self.distribution = QComboBox()
        for name, key in (("行为大类", "behaviors"), ("具体主题 · 前 100 项", "topics"), ("应用", "apps")):
            self.distribution.addItem(name, key)
        self.distribution.currentIndexChanged.connect(lambda: self._show_distribution(self._snapshot))
        header.addWidget(self.distribution)
        panel_layout.addLayout(header)
        self.capture_hint = label("")
        panel_layout.addWidget(self.capture_hint)
        self.apps_table = QTableWidget(0, 3)
        self.apps_table.setHorizontalHeaderLabels(["应用", "使用时长", "今日占比"])
        self.apps_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.apps_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.apps_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.apps_table.verticalHeader().hide()
        self.apps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.apps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.apps_table.setShowGrid(False)
        panel_layout.addWidget(self.apps_table)
        self.overview_empty = label("暂时没有记录。开始使用应用后，这里会显示今天的时间分布。")
        panel_layout.addWidget(self.overview_empty)
        layout.addWidget(panel, 1)
        self.overview_error = label("")
        self.overview_error.setStyleSheet("color: #bd4450;")
        layout.addWidget(self.overview_error)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        page.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self.sections.addTab(scroll, "总览")

    def _build_rules(self) -> None:
        page, layout = section("提醒规则", "由你定义工作、无意义与禁止内容；规则保存后开始生效。")
        row = QHBoxLayout()
        row.addWidget(button("＋ 添加规则", self.add_rule, True))
        row.addWidget(button("编辑", self.edit_rule))
        delete = button("删除", self.delete_rule)
        delete.setProperty("danger", True)
        row.addWidget(delete)
        row.addStretch()
        row.addWidget(button("测试当前窗口", self.test_rules))
        layout.addLayout(row)
        self.rules_table = QTableWidget(0, 5)
        self.rules_table.setHorizontalHeaderLabels(["启用", "规则名称", "分类", "匹配位置", "包含文字"])
        self.rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rules_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.rules_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rules_table.verticalHeader().hide()
        self.rules_table.setShowGrid(False)
        header = self.rules_table.horizontalHeader()
        for column in (0, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column in (1, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.rules_table.cellDoubleClicked.connect(lambda *_: self.edit_rule())
        layout.addWidget(self.rules_table, 1)
        self.rules_feedback = label("内置分类：QQ 为分心，微信为工作。可添加规则覆盖默认分类。")
        layout.addWidget(self.rules_feedback)
        panel, panel_layout = card_layout()
        self.alerts_enabled = QCheckBox("启用使用提醒（含 QQ 密度提醒）")
        self.alerts_enabled.setChecked(self.service.config.alerts.enabled)
        panel_layout.addWidget(self.alerts_enabled)
        thresholds = QHBoxLayout()
        self.distraction_seconds = QSpinBox()
        self.blocked_seconds = QSpinBox()
        for spin in (self.distraction_seconds, self.blocked_seconds):
            spin.setRange(1, 86400)
            spin.setSuffix(" 秒")
        self.distraction_seconds.setValue(self.service.config.alerts.distraction_seconds)
        self.blocked_seconds.setValue(self.service.config.alerts.blocked_seconds)
        thresholds.addWidget(label("无意义内容"))
        thresholds.addWidget(self.distraction_seconds)
        thresholds.addSpacing(20)
        thresholds.addWidget(label("禁止内容"))
        thresholds.addWidget(self.blocked_seconds)
        thresholds.addStretch()
        panel_layout.addLayout(thresholds)
        panel_layout.addWidget(label("普通内容按连续分类计时，离开即重置；禁止类优先。QQ 使用下方滚动密度提醒。"))
        self.qq_density_enabled = QCheckBox("QQ 密度提醒（微信默认按工作分类）")
        self.qq_density_enabled.setChecked(self.service.config.alerts.qq_density_enabled)
        panel_layout.addWidget(self.qq_density_enabled)
        qq_row = QHBoxLayout()
        self.qq_window = QSpinBox(); self.qq_window.setRange(1, 1440); self.qq_window.setSuffix(" 分钟")
        self.qq_threshold = QSpinBox(); self.qq_threshold.setRange(1, 1440); self.qq_threshold.setSuffix(" 分钟")
        self.qq_window.setValue(self.service.config.alerts.qq_window_seconds // 60)
        self.qq_threshold.setValue(self.service.config.alerts.qq_threshold_seconds // 60)
        qq_row.addWidget(label("最近")); qq_row.addWidget(self.qq_window)
        qq_row.addWidget(label("内累计使用达到")); qq_row.addWidget(self.qq_threshold); qq_row.addStretch()
        panel_layout.addLayout(qq_row)
        panel_layout.addWidget(label("切换窗口仍会累计 QQ 使用；同一轮高密度只提醒一次。自定义规则可覆盖 QQ / 微信的默认分类。"))
        layout.addWidget(panel)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("保存规则与阈值", self.save_rules, True))
        layout.addLayout(row)
        page.setMinimumHeight(940)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setWidget(page)
        page.setAutoFillBackground(False); scroll.viewport().setAutoFillBackground(False)
        self.sections.addTab(scroll, "提醒规则")
        self._render_rules()

    def _build_reports(self) -> None:
        page, layout = section("报告", "回顾白天的投入与夜晚的节奏。未配置 AI 时也能生成本地报告。")
        outer_page, outer_layout = page, layout
        self.report_tabs = QTabWidget()
        self.timeline_panel = TimelinePanel(self.service)
        self.report_tabs.addTab(self.timeline_panel, "活动时间轴 / 区间报告")
        history = QWidget()
        layout = QVBoxLayout(history)
        layout.setContentsMargins(0, 14, 0, 0)
        layout.setSpacing(14)
        self.report_tabs.addTab(history, "报告记录 / 日周月报")
        outer_layout.addWidget(self.report_tabs, 1)
        controls = QHBoxLayout()
        self.report_kind = QComboBox()
        self.report_kind.addItem("日报", "daily")
        self.report_kind.addItem("夜间专题", "night")
        self.report_kind.addItem("周报", "week")
        self.report_kind.addItem("月报", "month")
        controls.addWidget(self.report_kind)
        self.report_date = QDateEdit(QDate.currentDate())
        self.report_date.setCalendarPopup(True)
        self.report_date.setDisplayFormat("yyyy-MM-dd")
        controls.addWidget(self.report_date)
        self.generate_button = button("生成报告", self.generate_report, True)
        controls.addWidget(self.generate_button)
        controls.addWidget(button("刷新列表", self.refresh_reports))
        controls.addStretch()
        layout.addLayout(controls)
        layout.addWidget(label("日报从前一天的生成时刻算起。夜间专题按起始日选择，已计入次日日报。周报、月报按所选日期所在的自然周、月统计至当前。"))
        self.report_feedback = label("选择已有报告，或指定日期生成一份新报告。")
        layout.addWidget(self.report_feedback)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.report_list = QListWidget()
        self.report_list.setObjectName("reportList")
        self.report_list.setMinimumWidth(210)
        self.report_list.currentItemChanged.connect(self._show_report)
        self.report_browser = ReportBrowser()
        self.report_browser.setMarkdown("# 给时间一个回顾\n\n这里会展示你的使用统计与建议。\n\n报告中的图片和外部链接不会自动加载或打开。")
        splitter.addWidget(self.report_list)
        splitter.addWidget(self.report_browser)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([230, 600])
        layout.addWidget(splitter, 1)
        self.reports_page = outer_page
        self.sections.addTab(outer_page, "报告")

    def _build_settings(self) -> None:
        page, layout = section("设置", "你的数据和密钥始终由你掌控。修改后请点击保存。")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("settingsContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 8, 0)
        content_layout.setSpacing(16)
        ai, ai_layout = card_layout()
        ai_layout.addWidget(label("AI 分析 · DeepSeek", "sectionTitle"))
        config = self.service.config
        self.llm_enabled = QCheckBox("启用 AI 报告分析")
        self.llm_enabled.setChecked(config.llm.enabled)
        ai_layout.addWidget(self.llm_enabled)
        self.batch_analysis = QCheckBox("分时段分析（每份报告最多 3 次请求，可能增加费用）")
        self.batch_analysis.setChecked(config.llm.batch_analysis)
        ai_layout.addWidget(self.batch_analysis)
        form = QFormLayout()
        form.setSpacing(12)
        self.base_url_input = QLineEdit("https://api.deepseek.com")
        self.base_url_input.setReadOnly(True)
        self.model_input = QComboBox()
        self.model_input.addItems(["deepseek-chat", "deepseek-reasoner"])
        self.model_input.setCurrentText(config.llm.model)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("未配置密钥（可留空使用本地报告）")
        self.key_change = QCheckBox("更改密钥（留空保存会清除）")
        key_row = QWidget()
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key_input, 1)
        key_layout.addWidget(button("清除密钥", self.clear_key))
        form.addRow("服务地址", self.base_url_input)
        form.addRow("模型", self.model_input)
        form.addRow("API 密钥", key_row)
        form.addRow("", self.key_change)
        ai_layout.addLayout(form)
        self.include_titles = QCheckBox("允许向 AI 发送窗口标题")
        self.include_titles.setChecked(config.llm.include_window_titles)
        ai_layout.addWidget(self.include_titles)
        ai_layout.addWidget(label("启用 AI 后发送应用、时段、行为类别和获准的窗口标题。浏览器地址字段、截图和 OCR 文本不发送。标题可能包含私人信息。"))
        content_layout.addWidget(ai)
        collection, collection_layout = card_layout()
        collection_layout.addWidget(label("本地采集", "sectionTitle"))
        self.capture_titles = QCheckBox("记录窗口标题，用于识别页面主题和项目")
        self.capture_titles.setChecked(config.watcher.include_window_titles)
        collection_layout.addWidget(self.capture_titles)
        self.capture_pages = QCheckBox("记录浏览器域名和最多三级路径（去掉查询参数和片段）")
        self.capture_pages.setChecked(config.watcher.include_browser_pages)
        collection_layout.addWidget(self.capture_pages)
        self.capture_ocr = QCheckBox("本地 OCR，每 45 秒最多一次，仅保留命中的分类关键词")
        self.capture_ocr.setChecked(config.privacy.enable_ocr)
        collection_layout.addWidget(self.capture_ocr)
        collection_layout.addWidget(label("页面和 OCR 仅用于本地分析，会临时检查窗口标题以过滤敏感内容。OCR 只截取受支持的编辑器、阅读器和能识别地址的浏览器窗口，图片不落盘。过滤可能遗漏敏感信息。关闭不删除历史。"))
        self.idle_timeout = QSpinBox()
        self.idle_timeout.setRange(0, 86400)
        self.idle_timeout.setSuffix(" 秒")
        self.idle_timeout.setSpecialValueText("不按空闲暂停")
        self.idle_timeout.setValue(config.watcher.idle_timeout_seconds)
        collection_form = QFormLayout()
        collection_form.addRow("无键鼠输入后暂停记录", self.idle_timeout)
        self.reading_idle = QSpinBox()
        self.reading_idle.setRange(0, 1800)
        self.reading_idle.setSuffix(" 秒")
        self.reading_idle.setSpecialValueText("沿用普通超时")
        self.reading_idle.setValue(config.watcher.reading_idle_seconds)
        collection_form.addRow("阅读器和播放器延长至", self.reading_idle)
        collection_layout.addLayout(collection_form)
        content_layout.addWidget(collection)
        schedule, schedule_layout = card_layout()
        schedule_layout.addWidget(label("自动报告", "sectionTitle"))
        self.reports_enabled = QCheckBox("启用定时报告（桌面工具运行期间）")
        self.reports_enabled.setChecked(config.reports.enabled)
        schedule_layout.addWidget(self.reports_enabled)
        schedule_form = QFormLayout()
        self.daily_time = QTimeEdit(QTime.fromString(config.reports.daily_time, "HH:mm"))
        self.night_time = QTimeEdit(QTime.fromString(config.reports.night_end_time, "HH:mm"))
        for control in (self.daily_time, self.night_time):
            control.setDisplayFormat("HH:mm")
        schedule_form.addRow("日报生成时间", self.daily_time)
        schedule_form.addRow("夜晚结束时间", self.night_time)
        schedule_layout.addLayout(schedule_form)
        content_layout.addWidget(schedule)
        desktop, desktop_layout = card_layout()
        desktop_layout.addWidget(label("桌面行为", "sectionTitle"))
        self.minimize_to_tray = QCheckBox("关闭主窗口时隐藏到托盘")
        self.minimize_to_tray.setChecked(config.desktop.minimize_to_tray)
        self.start_minimized = QCheckBox("下次启动时最小化到托盘")
        self.start_minimized.setChecked(config.desktop.start_minimized)
        self.launch_at_login = QCheckBox("登录 Windows 后自动启动")
        self.launch_at_login.setChecked(config.desktop.launch_at_login)
        desktop_layout.addWidget(self.minimize_to_tray)
        desktop_layout.addWidget(self.start_minimized)
        desktop_layout.addWidget(self.launch_at_login)
        desktop_layout.addWidget(label("自动启动仅对当前 Windows 用户生效，登录后在托盘运行。系统托盘不可用时会显示主窗口。更改后点击保存设置生效。"))
        content_layout.addWidget(desktop)
        content_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        row = QHBoxLayout()
        self.settings_feedback = label("")
        row.addWidget(self.settings_feedback, 1)
        row.addWidget(button("保存设置", self.save_settings, True))
        layout.addLayout(row)
        self.sections.addTab(page, "监控设置")

    def toggle_pause(self) -> None:
        try:
            if self._snapshot.get("paused"):
                self.service.resume()
            else:
                self.service.pause()
            self.refresh_requested.emit()
        except Exception as exc:
            self.notify(f"无法更改采集状态：{exc}")

    def apply_snapshot(self, snapshot):
        old = self._snapshot
        if (snapshot.get("category") != old.get("category") or
                float(snapshot.get("episode_seconds", 0)) < float(old.get("episode_seconds", 0))):
            self._episode += 1
            self._alert_tokens.clear()
        self._snapshot = snapshot
        paused = bool(snapshot.get("paused"))
        running = bool(snapshot.get("running"))
        waiting = bool(snapshot.get("waiting_for_activity"))
        if paused:
            status = "采集已暂停"
        elif waiting:
            status = "暂停计时 · 等待活动"
        else:
            status = "● 正在记录" if running else "采集未运行"
        self.collection_status.setText(status)
        self.pause_button.setText("继续采集" if paused else "暂停采集")
        self.pause_button.setEnabled(running or waiting or paused)
        self.total_card.value.setText(format_duration(snapshot.get("today_total", 0)))
        self.current_card.value.setText(str(snapshot.get("current_app") or "暂无活动"))
        title = str(snapshot.get("current_title") or "等待活动窗口")
        self.current_card.detail.setText(title[:96] + ("…" if len(title) > 96 else ""))
        self.current_card.detail.setToolTip(title)
        self.episode_card.value.setText(format_duration(snapshot.get("episode_seconds", 0)))
        self.episode_card.detail.setText(CATEGORY_LABELS.get(snapshot.get("category", ""), "未分类"))
        self._show_distribution(snapshot)
        self.overview_error.setText(str(snapshot.get("last_error") or ""))

    def _show_distribution(self, snapshot):
        watcher = self.service.config.watcher
        hint = not (watcher.include_window_titles or watcher.include_browser_pages)
        self.capture_hint.setText("页面识别未开启，浏览器内的不同活动可能被合并。可在「监控设置 → 本地采集」中开启。" if hint else "")
        self.capture_hint.setVisible(hint)
        group = self.distribution.currentData()
        if group not in snapshot:
            group = "apps"
        self.apps_table.horizontalHeaderItem(0).setText({"behaviors": "行为", "topics": "行为 · 主题", "apps": "应用"}[group])
        apps = sorted(snapshot.get(group, []), key=lambda app: app.get("duration_seconds", 0), reverse=True)
        total = max(float(snapshot.get("today_total", 0)), sum(float(app.get("duration_seconds", 0)) for app in apps), 1)
        self.apps_table.setRowCount(len(apps))
        for row, app in enumerate(apps):
            duration = app.get("duration_seconds", 0)
            for column, text in enumerate((str(app.get("app", "未知应用")), format_duration(duration), f"{duration / total:.0%}")):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.apps_table.setItem(row, column, cell)
            self.apps_table.setRowHeight(row, 48)
        self.overview_empty.setVisible(not apps)
        self.key_input.setPlaceholderText("已保存（留空保留原密钥）" if snapshot.get("llm_configured") else "未配置密钥（可留空使用本地报告）")

    def handle_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "timeline":
            self.timeline_panel.load_event(event)
        elif kind == "alert":
            token = (str(event.get("category", "")), str(event.get("rule_name", "")), self._episode)
            if event.get("kind") != "qq_density" and token in self._alert_tokens:
                return
            self._alert_tokens.add(token)
            self._show_alert(event)
        elif kind == "report":
            if event.get("kind") == "custom":
                self._pending_reports = {key for key in self._pending_reports if key[0] not in ("week", "month")}
                self.timeline_panel.complete("区间报告已生成，可在报告记录中查看。")
                self.report_tabs.setCurrentIndex(1)
            raw_date = event.get("report_date")
            report_date = raw_date if isinstance(raw_date, date) else date.fromisoformat(str(raw_date))
            self._pending_reports.discard((event.get("kind"), report_date))
            self.generate_button.setEnabled(not self._pending_reports)
            self.report_feedback.setText("报告已生成。选择左侧条目查看。")
            self.refresh_reports(select_id=event.get("id"))
        elif kind == "info":
            self._pending_reports.clear()
            self.generate_button.setEnabled(True)
            self.report_feedback.setText(str(event.get("message") or "操作完成。"))
        elif kind == "error":
            message = str(event.get("message") or "发生未知错误")
            if self.timeline_panel.pending:
                self.timeline_panel.complete("区间报告生成失败：" + message)
            self.notify(message, 15000)
            if self._pending_reports:
                self._pending_reports.clear()
                self.generate_button.setEnabled(True)
                self.report_feedback.setText(f"生成失败：{message}。可重新生成。")

    def _show_alert(self, event: dict) -> None:
        category = CATEGORY_LABELS.get(event.get("category", ""), "使用")
        text = (f"QQ 最近一段时间使用过于密集：累计 {format_duration(event.get('elapsed_seconds', 0))}"
                if event.get("kind") == "qq_density" else
                f"{category}内容已连续使用 {format_duration(event.get('elapsed_seconds', 0))}")
        detail = str(event.get("message") or "稍作停顿，把注意力带回你真正想做的事。")
        if event.get("rule_name"):
            detail = f"规则：{event['rule_name']}\n\n{detail}"
        if self._alert_box is not None:
            self._alert_box.setText(text)
            self._alert_box.setInformativeText(detail)
            return
        box = QMessageBox(self.window())
        box.setWindowTitle("提醒")
        box.setIcon(QMessageBox.Icon.Information)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(text)
        box.setInformativeText(detail)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.button(QMessageBox.StandardButton.Ok).setText("知道了")
        box.setWindowModality(Qt.WindowModality.NonModal)
        box.setModal(False)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self._alert_box = box
        box.finished.connect(self._alert_finished)
        box.show()

    def _alert_finished(self, _result: int) -> None:
        if self._alert_box is not None:
            self._alert_box.deleteLater()
            self._alert_box = None

    def _render_rules(self) -> None:
        self.rules_table.setRowCount(len(self._rules))
        for row, rule in enumerate(self._rules):
            enabled = QTableWidgetItem()
            enabled.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            enabled.setCheckState(Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked)
            self.rules_table.setItem(row, 0, enabled)
            for column, text in enumerate((rule.name, CATEGORY_LABELS[rule.category], FIELD_LABELS[rule.field], rule.pattern), 1):
                self.rules_table.setItem(row, column, QTableWidgetItem(text))
            self.rules_table.setRowHeight(row, 46)

    def _sync_rule_checks(self) -> None:
        for row, rule in enumerate(self._rules):
            rule.enabled = self.rules_table.item(row, 0).checkState() == Qt.CheckState.Checked

    def add_rule(self) -> None:
        self._sync_rule_checks()
        dialog = RuleDialog(parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result_rule:
            self._rules.append(dialog.result_rule)
            self._render_rules()
            self.rules_feedback.setText("规则已添加，点击“保存规则与阈值”使其生效。")

    def edit_rule(self) -> None:
        row = self.rules_table.currentRow()
        if row < 0:
            self.rules_feedback.setText("请先选中一条规则。")
            return
        self._sync_rule_checks()
        dialog = RuleDialog(self._rules[row], self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result_rule:
            self._rules[row] = dialog.result_rule
            self._render_rules()
            self.rules_feedback.setText("规则已修改，保存后生效。")

    def delete_rule(self) -> None:
        row = self.rules_table.currentRow()
        if row < 0:
            self.rules_feedback.setText("请先选中要删除的规则。")
            return
        self._sync_rule_checks()
        del self._rules[row]
        self._render_rules()
        self.rules_feedback.setText("规则已删除，保存后生效。")

    def test_rules(self) -> None:
        self._sync_rule_checks()
        # Use the last background snapshot. Focusing this UI must not change the test target.
        values = {"title": self._snapshot.get("current_title", ""), "app": self._snapshot.get("current_app", ""),
                  "process": self._snapshot.get("current_process", "")}
        if not any(values.values()):
            self.rules_feedback.setText("尚未采集到窗口，先切换到目标应用，等待采集后再测试。")
            return
        priority = {"blocked": 0, "distraction": 1, "productive": 2}
        matches = [r for r in self._rules if r.enabled and r.pattern.casefold() in str(values.get(r.field, "")).casefold()]
        matches.sort(key=lambda rule: priority[rule.category])
        if matches:
            matched = matches[0]
            self.rules_feedback.setText(f"当前窗口命中：{matched.name} · {CATEGORY_LABELS[matched.category]}（{FIELD_LABELS[matched.field]}包含“{matched.pattern}”）。")
        else:
            from datetime import datetime
            from sut.models import ForegroundContext
            from sut.rules import match_rule
            default = match_rule(ForegroundContext(ts=datetime.now().astimezone(), app=values['app'],
                                 process_name=values['process'], window_title=values['title']), [])
            self.rules_feedback.setText(f"默认聊天分类：{default.name} · {CATEGORY_LABELS[default.category]}" if default
                                       else "当前窗口未命中任何启用的规则，将保持未分类。")

    def save_rules(self) -> None:
        self._sync_rule_checks()
        config = self.service.config.model_copy(deep=True)
        config.rules = [rule.model_copy(deep=True) for rule in self._rules]
        config.alerts.enabled = self.alerts_enabled.isChecked()
        config.alerts.distraction_seconds = self.distraction_seconds.value()
        config.alerts.blocked_seconds = self.blocked_seconds.value()
        config.alerts.qq_density_enabled = self.qq_density_enabled.isChecked()
        config.alerts.qq_window_seconds = self.qq_window.value() * 60
        config.alerts.qq_threshold_seconds = self.qq_threshold.value() * 60
        try:
            config = type(config).model_validate(config.model_dump())
            self.service.save_settings(config, api_key=None)
        except Exception as exc:
            self.rules_feedback.setText(f"保存失败：{exc}")
            return
        self.rules_feedback.setText("规则与提醒阈值已保存。")

    def clear_key(self) -> None:
        self.key_input.clear()
        self.key_change.setChecked(True)
        self.settings_feedback.setText("已标记清除密钥，点击保存设置后生效。")

    def save_settings(self) -> None:
        config = self.service.config.model_copy(deep=True)
        config.llm.enabled = self.llm_enabled.isChecked()
        config.llm.batch_analysis = self.batch_analysis.isChecked()
        config.llm.base_url = "https://api.deepseek.com"
        config.llm.model = self.model_input.currentText()
        config.watcher.include_window_titles = self.capture_titles.isChecked()
        config.watcher.include_browser_pages = self.capture_pages.isChecked()
        config.privacy.enable_screenshot = config.privacy.enable_ocr = self.capture_ocr.isChecked()
        config.watcher.reading_idle_seconds = self.reading_idle.value()
        config.watcher.idle_timeout_seconds = self.idle_timeout.value()
        config.llm.include_window_titles = self.include_titles.isChecked()
        config.reports.enabled = self.reports_enabled.isChecked()
        config.reports.daily_time = self.daily_time.time().toString("HH:mm")
        config.reports.night_end_time = self.night_time.time().toString("HH:mm")
        config.desktop.minimize_to_tray = self.minimize_to_tray.isChecked()
        config.desktop.start_minimized = self.start_minimized.isChecked()
        config.desktop.launch_at_login = self.launch_at_login.isChecked()
        key = self.key_input.text().strip()
        key_update = key if key or self.key_change.isChecked() else None
        try:
            if not config.llm.model:
                raise ValueError("请填写模型名称")
            config = type(config).model_validate(config.model_dump())
            self.service.save_settings(config, api_key=key_update)
        except Exception as exc:
            # Do not echo an exception that might include submitted secret material.
            message = str(exc)
            if key:
                message = message.replace(key, "[密钥已隐藏]")
            self.settings_feedback.setText(f"保存失败：{message}")
            return
        self.key_input.clear()
        self.key_change.setChecked(False)
        self.settings_feedback.setText("设置已保存。")
        self.refresh_requested.emit()

    def generate_report(self) -> None:
        kind = self.report_kind.currentData()
        report_date = self.report_date.date().toPython()
        try:
            if kind in ("week", "month"):
                if kind == "week":
                    start = report_date - timedelta(days=report_date.weekday())
                    stop = start + timedelta(days=7)
                else:
                    start = report_date.replace(day=1)
                    stop = (start + timedelta(days=32)).replace(day=1)
                self.service.request_range_report(start_of_local_date(start),
                                                  min(start_of_local_date(stop), datetime.now().astimezone()))
            else:
                self.service.request_report(kind, report_date, force=True)
        except Exception as exc:
            self.report_feedback.setText(f"无法生成报告：{exc}")
            return
        self._pending_reports.add((kind, report_date))
        self.generate_button.setEnabled(False)
        self.report_feedback.setText("正在后台生成报告…你可以继续使用其他页面。未配置 AI 时将生成本地报告。")

    def refresh_reports(self, _checked: bool = False, *, select_id=None) -> None:
        try:
            reports = self.service.list_reports()
        except Exception as exc:
            self.report_feedback.setText(f"读取报告失败：{exc}")
            return
        current = self.report_list.currentItem()
        selected = select_id if select_id is not None else (current.data(Qt.ItemDataRole.UserRole) if current else None)
        self.report_list.blockSignals(True)
        self.report_list.clear()
        for record in reports:
            kind = {"daily": "日报", "night": "夜间专题", "custom": "区间报告"}.get(record.kind, record.kind)
            source = "本地统计" if record.source in ("local", "fallback", "local_fallback") else "AI 分析"
            item = QListWidgetItem(f"{record.report_date:%Y-%m-%d}  {kind}\n{source}" + (" · AI 未完成" if record.error else ""))
            if record.kind == "custom":
                start, end = record.period_start.astimezone(), record.period_end.astimezone()
                item.setText(f"{range_name(start, end)}\n{start:%m-%d %H:%M} → {end:%m-%d %H:%M}\n{source}")
            item.setData(Qt.ItemDataRole.UserRole, record.id)
            self.report_list.addItem(item)
            if record.id == selected:
                self.report_list.setCurrentItem(item)
        self.report_list.blockSignals(False)
        if self.report_list.currentItem():
            self._show_report(self.report_list.currentItem())
        elif self.report_list.count():
            self.report_list.setCurrentRow(0)
        elif not self._pending_reports:
            self.report_feedback.setText("还没有报告。选择日期后点击“生成报告”。")

    def _show_report(self, item, _previous=None) -> None:
        if item is None:
            return
        try:
            record = self.service.get_report(item.data(Qt.ItemDataRole.UserRole))
            if record is None:
                self.report_feedback.setText("这份报告已不存在，请刷新列表。")
                return
            self.report_browser.setMarkdown(record.markdown)
            if record.error:
                self.report_feedback.setText(f"AI 分析未完成，已保留本地报告：{record.error}")
            elif not self._pending_reports:
                self.report_feedback.setText("报告已加载 · 图片及外部链接不会自动加载或打开。")
        except Exception as exc:
            self.report_feedback.setText(f"打开报告失败：{exc}")
