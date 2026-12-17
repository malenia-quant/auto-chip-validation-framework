"""
CrashSensor 离心机测试数据自动化处理软件 GUI (工业量产版 V2.4)
Author: mozial

严格遵循 ft_production_test (ft_gui_main.py) 视觉与配色规范：
- 字体规范：Microsoft YaHei UI 11pt，Tab 与 LabelFrame 标题加粗，控制台采用 Consolas 10pt
- 配色体系：基底中性灰 #f0f0f0，表头与卡片 #e0e0e0，状态指示灯 PASS #4CAF50 / FAIL #F44336
- 取消默认全屏，窗口自适应内容长宽 (1060x680)
- 流水线全部居中对齐，指示灯最右侧严格同列对齐，圆圈放大为 16px
- 3合1 CAN 盒智能按钮，未连接 CAN 盒严禁启动采集
- 按钮按工艺流自然重编：Axis1 采集为 ①，Axis1 解析为 ②，Axis2 采集为 ③，Axis2 解析为 ④，合流为 ⑤
- 离心机 1 执行 Axis1/2 处理后立即导出 ProcessedData1 与 IdCheck 两份规范文件
"""

import os
import re
import sys
import time
import threading
import queue
import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText
from typing import Optional, Dict, Any, List
import pandas as pd
import numpy as np

# 启用 Windows 原生高分屏 High-DPI 缩放感知
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from processor.can_data_parser import CentrifugeCANParser
from processor.centrifuge_processor import CentrifugeProcessor
from processor.calibration_processor import CalibrationProcessor, SpanGateError
from processor.result_consolidator import ResultConsolidator, DataMerger
from processor.can_collector import ZLGCanCollector, CanCaptureError


# ================= 全局统一字体与样式常量 =================
FONT_FAMILY = "Microsoft YaHei UI"
FONT_BASE = (FONT_FAMILY, 10)            # 标准文字
FONT_BTN = (FONT_FAMILY, 9)              # 紧凑按钮字体 (减小按钮高度，上移 Console)
FONT_BOLD = (FONT_FAMILY, 10, "bold")    # 边框大标题与看板加粗
FONT_TAB = (FONT_FAMILY, 10)             # Tab 切换标题
FONT_CONSOLE = ("Consolas", 9)


# ================= 中英文双语语言字典 =================
I18N = {
    "zh": {
        "app_title": "CrashSensor 离心机测试数据自动化处理软件",
        "top_group": " 生产批次与设备连接 ",
        "lbl_lot": "批次号LOT:",
        "lbl_date": "测试日期:",
        "lbl_lang": "语言 / Language:",
        "can_open": "打开CAN盒",
        "can_close": "关闭CAN盒",
        "can_opened_msg": "USBCANFD-200U 设备已成功连接就绪！",
        "can_closed_msg": "CAN 盒设备已释放并关闭。",
        "tab_c1": "第一次离心机",
        "tab_c1_rw": "第一次离心机补测",
        "tab_c2": "第二次离心机性能测试",
        "tab_c2_rw": "第二次离心机补测",
        "tab_cfg": "系统配置",
        "btn_browse": "浏览...",
        "btn_capture": "实时采集",
        "btn_stop_capture": "停止采集",
        "btn_reset": "重置清空数据",
        "tip_c1": "[操作提示] 流程: ①实时采集(实时写入) → 器件上电 → 点击【ID Check】核对器件 → 启动离心机旋转 → 停止采集 → 数据解析。",
        "tip_c2": "[操作提示] 流程: ①实时采集(实时写入) → 器件上电 → 点击【ID Check】核对器件 → 启动离心机旋转 → 停止采集 → 数据解析。",
        "step_pending": "待执行",
        "step_running": "进行中...",
        "step_success": "已完成",
        "step_failed": "异常",
        "c1_step1_btn": "① Axis1 采集",
        "c1_idcheck_a1": "Axis1 ID Check (仅检器件ID)",
        "c1_step2": "② Axis1 数据解析",
        "c1_step3_btn": "③ Axis2 采集",
        "c1_idcheck_a2": "Axis2 ID Check (仅检器件ID)",
        "c1_step4": "④ Axis2 数据解析",
        "c1_step5": "⑤ 双轴合流标定",
        "c1_rw_step1_lbl": "待复测清单 (CSV):",
        "c1_rw_step2_btn": "② 补测 CAN 采集",
        "c1_rw_step3": "③ 执行补测缝合",
        "c2_step1_btn": "① Axis1 验证采集 (160g)",
        "c2_idcheck_a1": "Axis1 ID Check (仅检器件ID)",
        "c2_single_a1": "② Axis1 一次测试数据处理 (160g)",
        "c2_step2_btn": "③ Axis2 验证采集 (160g)",
        "c2_idcheck_a2": "Axis2 ID Check (仅检器件ID)",
        "c2_single_a2": "④ Axis2 一次测试数据处理 (160g)",
        "c2_step3": "⑤ 执行双轴验证处理 (160g)",
        "c2_step4": "⑥ 导出整合报表",
        "c2_rw_step1_lbl": "C2 待复测清单 (CSV):",
        "c2_rw_step2_btn": "② 补测 CAN 采集",
        "c2_rw_step3": "③ 执行补测缝合",
        "c2_zero_p": "零偏正阈值 (LSB):",
        "c2_zero_n": "零偏负阈值 (LSB):",
        "c2_step_mode": "步进模式:",
        "c2_fixed_step": "固定步长 (g):",
        "c2_custom_seq": "自定义序列 (g):",
        "mode_fixed": "固定步进",
        "mode_custom": "自定义序列",
        "rework_target_axis": "补测目标轴向:",
        "rw_only_a1": "仅补测 Axis1",
        "rw_only_a2": "仅补测 Axis2",
        "safety_lock": "[安全互锁锁定: 严禁自动跨轴步进]",
        "btn_select_list": "选择清单...",
        "btn_open_c1_dir": "打开第一次离心机目录",
        "btn_open_c2_dir": "打开第二次离心机目录",
        "btn_open_mtp_dir": "打开 MTP_DATA 目录",
        "btn_clear_log": "清空控制台日志",
        "log_group": " 运行日志与控制台 (Log Console) ",
        "ready_status": "系统待机就绪",
        "btn_save_cfg": "保存并持久化应用系统参数",
        "cfg_p_range": "传感器物理设计量程 (g):",
        "cfg_t_limit": "离心机测试量程上限 (g):",
        "cfg_scale": "量程折算比例 (Scale Factor):",
        "cfg_core_formula": "标定公式核心分子:",
        "cfg_span_min": "Span 门禁下限 (S_min):",
        "cfg_span_max": "Span 门禁上限 (S_max):",
        "cfg_step_th": "阶跃突变检测阈值 (Step Threshold):",
        "cfg_steady": "稳态采样提取策略:",
        "cfg_discard": "启动过渡过滤帧数 (discard_frames):",
    },
    "en": {
        "app_title": "CrashSensor Centrifuge Test Data Processor",
        "top_group": " Production Lot & Hardware Connection ",
        "lbl_lot": "Lot No. LOT:",
        "lbl_date": "Test Date:",
        "lbl_lang": "Language / 语言:",
        "can_open": "Open CAN Box",
        "can_close": "Close CAN Box",
        "can_opened_msg": "USBCANFD-200U device connected successfully!",
        "can_closed_msg": "CAN device released and closed.",
        "tab_c1": "Centrifuge 1 Calibration",
        "tab_c1_rw": "Centrifuge 1 Rework",
        "tab_c2": "Centrifuge 2 Verification",
        "tab_c2_rw": "Centrifuge 2 Rework",
        "tab_cfg": "System Configuration",
        "btn_browse": "Browse...",
        "btn_capture": "Capture",
        "btn_stop_capture": "Stop Capture",
        "btn_reset": "Reset / Clear Inputs & Status",
        "tip_c1": "[Notice] Start live capture before powering on turntable/sensors; click Stop when finished.",
        "tip_c2": "[Notice] Start live capture before powering on turntable/sensors; click Stop when finished.",
        "step_pending": "Pending",
        "step_running": "Running...",
        "step_success": "Passed",
        "step_failed": "Failed",
        "c1_step1_btn": "Axis1 Data Capture",
        "c1_idcheck_a1": "Axis1 ID Check (ID Only)",
        "c1_step2": "Axis1 Data Parsing",
        "c1_step3_btn": "Axis2 Data Capture",
        "c1_idcheck_a2": "Axis2 ID Check (ID Only)",
        "c1_step4": "Axis2 Data Parsing",
        "c1_step5": "Dual-Axis Calibration & Tri-Lists Export",
        "c1_rw_step1_lbl": "Load Rework Whitelist (CSV):",
        "c1_rw_step2_btn": "Rework CAN Data Capture",
        "c1_rw_step3": "Stitch Rework Data & Close Loop",
        "c2_step1_btn": "Axis1 Verification Capture (160g)",
        "c2_idcheck_a1": "Axis1 ID Check (ID Only)",
        "c2_single_a1": "Axis1 Single-Run Data Processing (160g)",
        "c2_step2_btn": "Axis2 Verification Capture (160g)",
        "c2_idcheck_a2": "Axis2 ID Check (ID Only)",
        "c2_single_a2": "Axis2 Single-Run Data Processing (160g)",
        "c2_step3": "Dual-Axis Verification Processing (160g)",
        "c2_step4": "Export Centrifuge 2 Integration Report",
        "c2_rw_step1_lbl": "Load C2 Rework Whitelist (CSV):",
        "c2_rw_step2_btn": "C2 Rework CAN Data Capture",
        "c2_rw_step3": "Stitch C2 Rework Data & Close Loop",
        "c2_zero_p": "Zero Div Positive (LSB):",
        "c2_zero_n": "Zero Div Negative (LSB):",
        "c2_step_mode": "Step Mode:",
        "c2_fixed_step": "Fixed Step (g):",
        "c2_custom_seq": "Custom Sequence (g):",
        "mode_fixed": "Fixed Step",
        "mode_custom": "Custom Sequence",
        "rework_target_axis": "Target Rework Axis:",
        "rw_only_a1": "Axis1 Only",
        "rw_only_a2": "Axis2 Only",
        "safety_lock": "[Safety Lock Active: Cross-Axis Prohibited]",
        "btn_select_list": "Select List...",
        "btn_open_c1_dir": "Open Centrifuge 1 Folder",
        "btn_open_c2_dir": "Open Centrifuge 2 Folder",
        "btn_open_mtp_dir": "Open MTP_DATA Folder",
        "btn_clear_log": "Clear Console Log",
        "log_group": " Run Log & Console (Log Console) ",
        "ready_status": "System Ready (Standby)",
        "btn_save_cfg": "Save & Apply Settings",
        "cfg_p_range": "Sensor Physical Range (g):",
        "cfg_t_limit": "Centrifuge Test Limit (g):",
        "cfg_scale": "Scale Factor (Calculated):",
        "cfg_core_formula": "Calibration Core Numerator:",
        "cfg_span_min": "Span Minimum (S_min):",
        "cfg_span_max": "Span Maximum (S_max):",
        "cfg_step_th": "Step Threshold (LSB):",
        "cfg_steady": "Steady Plateau Extraction:",
        "cfg_discard": "Discard Initial Frames:",
    }
}


class StepIndicator(ttk.Frame):
    """
    流水线步骤红绿状态指示灯组件 (圆圈放大，居右同列严格对齐)：
    - 待执行 (Pending): 柔和灰色圆点 (#B0BEC5)
    - 进行中 (Running): 商务蓝色圆点 (#1976D2)
    - 已完成 (Passed): 工业稳健绿色圆点 (#2E7D32)
    - 异常 (Failed): 沉稳暗红圆点 (#C62828)
    """
    def __init__(self, parent, initial_text="待执行"):
        super().__init__(parent)
        # 紧凑指示灯尺寸 18x18，降低行高以释放底部 Console 与按钮空间
        self.canvas = tk.Canvas(self, width=18, height=18, highlightthickness=0, bd=0)
        self.canvas.pack(side=tk.LEFT, padx=(3, 4))
        self.lbl = ttk.Label(self, text=initial_text, font=FONT_BTN, width=8)
        self.lbl.pack(side=tk.LEFT)
        self.current_state = "pending"
        self.set_state("pending", initial_text)

    def set_state(self, state: str, text: str = ""):
        self.current_state = state
        self.canvas.delete("all")
        color_map = {
            "pending": ("#9E9E9E", "#757575"),    # 待机灰 (ft_gui_main 规范)
            "running": ("#2196F3", "#1976D2"),    # 进行中蓝
            "success": ("#4CAF50", "#388E3C"),    # 完成绿 (ft_gui_main 规范)
            "error":   ("#F44336", "#D32F2F"),    # 异常红 (ft_gui_main 规范)
        }
        fill_c, outline_c = color_map.get(state, ("#9E9E9E", "#757575"))
        self.canvas.create_oval(2, 2, 16, 16, fill=fill_c, outline=outline_c, width=2)
        if text:
            self.lbl.config(text=text)

    def update_text(self, text: str):
        if text:
            self.lbl.config(text=text)


# =========================================================================
# 22 通道工装定义与物理供电板映射 (25B-3 与 25D-4 未使用)
# 左列 (25A/B 负) 11 通道:
#   1(0*121) -> b1, 2(0*125) -> b5, 3(0*111) -> a1, 4(0*113) -> a3, 5(0*115) -> a5,
#   6(0*116) -> a6, 7(0*114) -> a4, 8(0*112) -> a2, 9(0*126) -> b6, 10(0*124) -> b4, 11(0*122) -> b2
# 右列 (25C/D 正) 11 通道:
#   1(0*142) -> d2, 2(0*146) -> d6, 3(0*132) -> c2, 4(0*134) -> c4, 5(0*136) -> c6,
#   6(0*135) -> c5, 7(0*133) -> c3, 8(0*131) -> c1, 9(0*145) -> d5, 10(0*143) -> d3, 11(0*141) -> d1
# =========================================================================
LEFT_CHANNELS = ["b1", "b5", "a1", "a3", "a5", "a6", "a4", "a2", "b6", "b4", "b2"]
RIGHT_CHANNELS = ["d2", "d6", "c2", "c4", "c6", "c5", "c3", "c1", "d5", "d3", "d1"]

LEFT_CHANNEL_INFO = [
    ("1(0*121)", 2, 1, "0x121", "b1"),
    ("2(0*125)", 2, 5, "0x125", "b5"),
    ("3(0*111)", 1, 1, "0x111", "a1"),
    ("4(0*113)", 1, 3, "0x113", "a3"),
    ("5(0*115)", 1, 5, "0x115", "a5"),
    ("6(0*116)", 1, 6, "0x116", "a6"),
    ("7(0*114)", 1, 4, "0x114", "a4"),
    ("8(0*112)", 1, 2, "0x112", "a2"),
    ("9(0*126)", 2, 6, "0x126", "b6"),
    ("10(0*124)", 2, 4, "0x124", "b4"),
    ("11(0*122)", 2, 2, "0x122", "b2"),
]

RIGHT_CHANNEL_INFO = [
    ("1(0*142)", 4, 2, "0x142", "d2"),
    ("2(0*146)", 4, 6, "0x146", "d6"),
    ("3(0*132)", 3, 2, "0x132", "c2"),
    ("4(0*134)", 3, 4, "0x134", "c4"),
    ("5(0*136)", 3, 6, "0x136", "c6"),
    ("6(0*135)", 3, 5, "0x135", "c5"),
    ("7(0*133)", 3, 3, "0x133", "c3"),
    ("8(0*131)", 3, 1, "0x131", "c1"),
    ("9(0*145)", 4, 5, "0x145", "d5"),
    ("10(0*143)", 4, 3, "0x143", "d3"),
    ("11(0*141)", 4, 1, "0x141", "d1"),
]

CHANNEL_TO_BOARD_SENSOR = {
    # 25A
    "a1": (1, 1), "a2": (1, 2), "a3": (1, 3), "a4": (1, 4), "a5": (1, 5), "a6": (1, 6),
    # 25B (b3 未使用)
    "b1": (2, 1), "b2": (2, 2), "b4": (2, 4), "b5": (2, 5), "b6": (2, 6),
    # 25C
    "c1": (3, 1), "c2": (3, 2), "c3": (3, 3), "c4": (3, 4), "c5": (3, 5), "c6": (3, 6),
    # 25D (d4 未使用)
    "d1": (4, 1), "d2": (4, 2), "d3": (4, 3), "d5": (4, 5), "d6": (4, 6),
}
CHANNEL_TO_SLOT = {ch: (b - 1) * 6 + (s - 1) for ch, (b, s) in CHANNEL_TO_BOARD_SENSOR.items()}
SLOT_TO_CHANNEL = {slot: ch for ch, slot in CHANNEL_TO_SLOT.items()}


class ChannelMatrixWidget(ttk.LabelFrame):
    """
    22 PCS 芯片工位通道监控矩阵：
    - 顶部当前更新数据名称 (Axis1 / Axis2 / 双轴合流标定 / 补测)
    - 左列表头: 25A/B 负 (标号如 1(0*121), 2(0*125)...)
    - 右列表头: 25C/D 正 (标号如 1(0*142), 2(0*146)...)
    - 显示格式: 上行物理标号与CAN ID，下行显示实测芯片后 6 位与实测读数/状态
    - 状态颜色: 绿色 pass, 黄色 缺失/待复测, 红色 fail, 浅灰 待机
    """
    COLOR_MAP = {
        "pass": ("#2E7D32", "#FFFFFF"),      # 绿色 pass
        "missing": ("#FFC107", "#000000"),   # 黄色 缺失
        "rework": ("#FFC107", "#000000"),    # 黄色 待复测 (严格统一为黄色)
        "fail": ("#C62828", "#FFFFFF"),      # 红色 fail
        "idle": ("#ECEFF1", "#546E7A"),      # 浅灰 待机清空
    }

    def __init__(self, parent, title=" 22 通道工装器件矩阵 "):
        super().__init__(parent, text=title)

        # 顶部当前更新数据名称
        top_bar = ttk.Frame(self)
        top_bar.pack(fill=tk.X, padx=6, pady=(3, 2))
        ttk.Label(top_bar, text="当前数据: ", font=FONT_BOLD).pack(side=tk.LEFT)
        self.lbl_data_name = ttk.Label(top_bar, text="[待机未运行]", font=FONT_BOLD, foreground="#1976D2")
        self.lbl_data_name.pack(side=tk.LEFT)

        # 矩阵表头与网格 (固定紧凑宽度，不拉伸)
        grid_box = ttk.Frame(self)
        grid_box.pack(fill=tk.BOTH, expand=False, padx=4, pady=(1, 2))

        ttk.Label(grid_box, text="25A/B 负", font=FONT_BOLD, foreground="#C62828", anchor=tk.CENTER).grid(row=0, column=0, padx=3, pady=(0, 2), sticky="ew")
        ttk.Label(grid_box, text="25C/D 正", font=FONT_BOLD, foreground="#1565C0", anchor=tk.CENTER).grid(row=0, column=1, padx=3, pady=(0, 2), sticky="ew")

        grid_box.columnconfigure(0, weight=0)
        grid_box.columnconfigure(1, weight=0)

        self.channel_cells = {}
        self.channel_labels = {}  # 兼容按 ch_str 如 'b1' 查找

        # 修复问题10 & 修改18/19: 放大右侧 22 通道矩阵宽度 (width=38)，完整展示 `序号(0*1xx) 芯片后6位 台阶-零位=净值` 不裁切
        for r in range(11):
            tag_l, b_l, s_l, can_l, ch_l = LEFT_CHANNEL_INFO[r]
            lbl_l = tk.Label(
                grid_box,
                text=f"{tag_l}",
                height=1,
                width=38,
                bg=self.COLOR_MAP["idle"][0],
                fg=self.COLOR_MAP["idle"][1],
                font=("Consolas", 8, "bold"),
                relief=tk.SOLID,
                borderwidth=1
            )
            lbl_l.grid(row=r+1, column=0, padx=2, pady=1)
            cell_data_l = {"label": lbl_l, "tag": tag_l, "can_id": can_l, "b_id": b_l, "s_id": s_l, "ch": ch_l}
            self.channel_cells[(b_l, s_l)] = cell_data_l
            self.channel_labels[ch_l] = lbl_l

            tag_r, b_r, s_r, can_r, ch_r = RIGHT_CHANNEL_INFO[r]
            lbl_r = tk.Label(
                grid_box,
                text=f"{tag_r}",
                height=1,
                width=38,
                bg=self.COLOR_MAP["idle"][0],
                fg=self.COLOR_MAP["idle"][1],
                font=("Consolas", 8, "bold"),
                relief=tk.SOLID,
                borderwidth=1
            )
            lbl_r.grid(row=r+1, column=1, padx=2, pady=1)
            cell_data_r = {"label": lbl_r, "tag": tag_r, "can_id": can_r, "b_id": b_r, "s_id": s_r, "ch": ch_r}
            self.channel_cells[(b_r, s_r)] = cell_data_r
            self.channel_labels[ch_r] = lbl_r

        # 暴露 status_labels 字典，便于以 (b_id, s_id) 元组直接访问 Label
        self.status_labels = {k: v["label"] for k, v in self.channel_cells.items()}

        # 底部图例 (严格收敛为红绿黄三色)
        leg = ttk.Frame(self)
        leg.pack(fill=tk.X, padx=4, pady=(3, 2))
        ttk.Label(leg, text="图例:", font=("Microsoft YaHei UI", 8)).pack(side=tk.LEFT, padx=(0, 4))
        for txt, st in [("Pass", "pass"), ("缺失/待复测", "rework"), ("Fail", "fail")]:
            bg_c, fg_c = self.COLOR_MAP[st]
            tk.Label(leg, text=f" {txt} ", bg=bg_c, fg=fg_c, font=("Microsoft YaHei UI", 8, "bold")).pack(side=tk.LEFT, padx=3)

    def set_data_name(self, name: str):
        self.lbl_data_name.config(text=f"[{name}]")

    def set_channel_status(self, board_id_or_ch, sensor_id_or_status, status: str = "", dev_code: str = "", val: Any = None):
        """
        统一设置通道状态、芯片号与实测数值
        支持:
        - set_channel_status(board_id, sensor_id, status, dev_code, val)
        - set_channel_status(channel_str, status)  # 兼容旧调用如 'b1', 'pass'
        """
        if isinstance(board_id_or_ch, int) and isinstance(sensor_id_or_status, int):
            b_id, s_id = board_id_or_ch, sensor_id_or_status
            st = status
        else:
            ch = str(board_id_or_ch)
            st = str(sensor_id_or_status)
            b_id, s_id = CHANNEL_TO_BOARD_SENSOR.get(ch, (0, 0))

        cell_info = self.channel_cells.get((b_id, s_id))
        if cell_info:
            lbl = cell_info["label"]
            tag = cell_info["tag"]
            bg_c, fg_c = self.COLOR_MAP.get(st, self.COLOR_MAP["idle"])

            dev_suffix = str(dev_code)[-6:] if (dev_code and str(dev_code) not in ("00000000000", "-", "None")) else ""
            if val is not None and isinstance(val, (int, float)):
                val_str = f"{val:.1f}"
            elif val is not None and str(val).strip() and str(val) != "None":
                val_str = str(val).strip()
            elif st == "pass":
                val_str = "Pass"
            elif st in ("rework", "missing"):
                val_str = "缺失" if not dev_suffix else "复测"
            elif st == "fail":
                val_str = "Fail"
            else:
                val_str = ""

            if dev_suffix and val_str:
                line_info = f"{dev_suffix} {val_str}"
            elif dev_suffix:
                line_info = dev_suffix
            elif val_str:
                line_info = val_str
            else:
                line_info = ""

            if line_info:
                lbl.config(text=f"{tag} {line_info}", bg=bg_c, fg=fg_c)
            else:
                lbl.config(text=f"{tag}", bg=bg_c, fg=fg_c)

    def reset_all(self):
        self.lbl_data_name.config(text="[待机未运行]")
        for cell_info in self.channel_cells.values():
            lbl = cell_info["label"]
            tag = cell_info["tag"]
            bg_c, fg_c = self.COLOR_MAP["idle"]
            lbl.config(text=f"{tag}", bg=bg_c, fg=fg_c)


class DailyYieldWidget(ttk.LabelFrame):
    """
    需求 11(2): 当日累计良率统计卡片 (断点记录恢复)
    """
    def __init__(self, parent, consolidator, title=" 当日累计良率统计 (断点记录) "):
        super().__init__(parent, text=title)
        self.consolidator = consolidator

        box = ttk.Frame(self)
        box.pack(fill=tk.X, padx=6, pady=(4, 4))

        self.lbl_pass = ttk.Label(box, text="当日累计 Pass: 0 pcs", font=FONT_BOLD, foreground="#2E7D32")
        self.lbl_pass.grid(row=0, column=0, sticky=tk.W, padx=4, pady=2)

        self.lbl_fail = ttk.Label(box, text="当日累计 Fail: 0 pcs", font=FONT_BOLD, foreground="#C62828")
        self.lbl_fail.grid(row=0, column=1, sticky=tk.W, padx=8, pady=2)

        self.lbl_yield = ttk.Label(box, text="当日综合良率: 0.0%", font=FONT_BOLD, foreground="#1976D2")
        self.lbl_yield.grid(row=1, column=0, sticky=tk.W, padx=4, pady=2)

        self.lbl_file = ttk.Label(box, text="断点记录: 待机", font=("Microsoft YaHei UI", 8), foreground="#78909C")
        self.lbl_file.grid(row=1, column=1, sticky=tk.W, padx=8, pady=2)

    def refresh(self, daily_dir: str, date_str: Optional[str] = None):
        res = self.consolidator.load_daily_yield(daily_dir, date_str)
        p = res.get("total_pass", 0)
        fl = res.get("total_fail", 0)
        yr = res.get("yield_rate", 0.0)
        self.lbl_pass.config(text=f"当日累计 Pass: {p} pcs")
        self.lbl_fail.config(text=f"当日累计 Fail: {fl} pcs")
        self.lbl_yield.config(text=f"当日综合良率: {yr:.1f}%")
        fn = os.path.basename(res.get("file_path", ""))
        self.lbl_file.config(text=f"断点记录: {fn}")


class CentrifugeGUI:
    """CrashSensor 离心机测试数据综合控制台"""

    def __init__(self, root: tk.Tk, data_root: Optional[str] = None):
        self.root = root
        self.lang = "zh"
        self.root.title(I18N[self.lang]["app_title"])
        
        # 适配 1080p 及高分屏缩放，避免 minsize 过高把底部按钮挤出屏幕
        self.root.minsize(1100, 720)
        try:
            self.root.state('zoomed')
        except Exception:
            self.root.geometry("1200x820")

        # 安全关闭协议
        self.root.protocol("WM_DELETE_WINDOW", self._on_window_close)

        # 核心引擎初始化
        self.base_dir = os.path.dirname(os.path.abspath(__file__))
        self.config_path = os.path.join(self.base_dir, "config", "settings.ini")
        self.data_root = os.path.abspath(data_root) if data_root else os.path.abspath(os.path.join(self.base_dir, "..", "data_conlidation"))

        self.can_parser = CentrifugeCANParser()
        self.cent_processor = CentrifugeProcessor(config_path=self.config_path)
        self.cal_processor = CalibrationProcessor(config_path=self.config_path)
        self.consolidator = ResultConsolidator(base_output_dir=self.data_root)
        self.data_merger = DataMerger()
        self.can_collector = ZLGCanCollector()
        self.last_cal_reg_dir: Optional[str] = None

        # 数据缓存字典
        self.c1_mode_a = {
            "axis1_file": None,
            "axis2_file": None,
            "axis1_results": None,
            "axis2_results": None,
        }
        self.c1_mode_b = {
            "rework_list_file": None,
            "rework_can_file": None,
            "whitelist_slots": [],
            "whitelist_devices": [],
        }
        self.c2_mode_a = {
            "axis1_file": None,
            "axis2_file": None,
            "axis1_results": None,
            "axis2_results": None,
        }
        self.c2_mode_b = {
            "rework_list_file": None,
            "rework_can_file": None,
            "whitelist_slots": [],
            "whitelist_devices": [],
        }

        # 线程安全消息队列
        self.log_queue = queue.Queue()
        self.callback_queue = queue.Queue()

        # 初始化变量与控件
        self._init_variables()
        self._setup_styles()
        self._build_ui()
        self.refresh_top_yield()
        self._start_polling()

        self.log(f"系统初始化就绪，已加载 settings.ini 配置文件，当前批次号: LOT{self.lot_var.get()} (已启用缓存自动恢复)。")

    def _t(self, key: str) -> str:
        return I18N.get(self.lang, {}).get(key, key)

    def _init_variables(self):
        """初始化全部绑定变量"""
        self.lang_var = tk.StringVar(value="中文")
        today_str = datetime.datetime.now().strftime("%Y-%m-%d")
        self.date_var = tk.StringVar(value=today_str)
        # 启用 LOT 持久化缓存与当日目录/良率表综合恢复判定，避免重启软件总是重置回 1
        init_lot = self.consolidator.load_cached_lot(date_str=today_str)
        self._suppress_lot_cache_save = False
        self.lot_var = tk.StringVar(value=str(init_lot))
        self.lot_var.trace_add("write", self._on_lot_changed)
        self.date_var.trace_add("write", self._on_date_changed)
        self.progress_var = tk.DoubleVar(value=0.0)
        self.status_var = tk.StringVar(value="待机就绪 (Ready)")

        # CAN 硬件采集与 3合1 连接状态变量
        self.is_capturing_var = tk.BooleanVar(value=False)
        self.can_connected_var = tk.BooleanVar(value=False)
        self.active_capture_key: Optional[str] = None
        self.active_capture_btn = None
        self.capture_buttons = []

        # Centrifuge 1 变量 (地址框宽度 24)
        self.c1_axis1_path_var = tk.StringVar(value="")
        self.c1_axis2_path_var = tk.StringVar(value="")
        self.c1_proc2_axis1_path_var = tk.StringVar(value="")
        self.c1_proc2_axis2_path_var = tk.StringVar(value="")
        self.c1_rework_list_path_var = tk.StringVar(value="")
        self.c1_rework_can_path_var = tk.StringVar(value="")
        self.c1_rework_axis_var = tk.StringVar(value="Axis1")
        self.c1_summary_var = tk.StringVar(value="首测状态: 待机就绪")

        # Centrifuge 2 变量
        self.c2_axis1_path_var = tk.StringVar(value="")
        self.c2_axis2_path_var = tk.StringVar(value="")
        self.c2_rework_list_path_var = tk.StringVar(value="")
        self.c2_rework_can_path_var = tk.StringVar(value="")
        self.c2_rework_axis_var = tk.StringVar(value="Axis1")
        self.c2_summary_var = tk.StringVar(value="验证状态: 待机就绪")

        # Centrifuge 2 算法参数 (修改16 & 修改19-第2/4项: 二次烧录关闭慢偏仅测160g单台阶，目标偏离零位 320±5 LSB)
        self.c2_zero_p_var = tk.DoubleVar(value=35.0)
        self.c2_zero_n_var = tk.DoubleVar(value=-35.0)
        self.c2_target_160g_var = tk.DoubleVar(value=320.0)
        self.c2_tol_160g_var = tk.DoubleVar(value=5.0)
        self.c2_step_mode_display_var = tk.StringVar(value="自定义序列")
        self.c2_step_mode_var = tk.StringVar(value="custom_sequence")
        self.c2_fixed_step_var = tk.DoubleVar(value=160.0)
        self.c2_custom_seq_var = tk.StringVar(value="-160 160")

        # 需求 4 & 二次独立计数: 顶部良率统计看板变量 (一次与二次分别独立按芯片编号去重计数)
        self.stat_today_pass_var = tk.StringVar(value="当日PASS: 0")
        self.stat_today_fail_var = tk.StringVar(value="当日FAIL: 0")
        self.stat_all_pass_var = tk.StringVar(value="全部PASS: 0")
        self.stat_all_fail_var = tk.StringVar(value="全部FAIL: 0")
        self.stat_today_yield_var = tk.StringVar(value="当日良率: 0.0%")
        self.stat_c2_today_pass_var = tk.StringVar(value="二次当日PASS: 0")
        self.stat_c2_today_fail_var = tk.StringVar(value="二次当日FAIL: 0")
        self.stat_c2_all_pass_var = tk.StringVar(value="二次全部PASS: 0")
        self.stat_c2_all_fail_var = tk.StringVar(value="二次全部FAIL: 0")

        # 系统与门禁参数配置 (需求 7: 整数不带小数)
        self.cfg_physical_range_var = tk.IntVar(value=240)
        self.cfg_test_limit_var = tk.IntVar(value=160)
        self.cfg_scale_var = tk.DoubleVar(value=round(240.0 / 160.0, 3))
        self.cfg_core_formula_var = tk.StringVar(value="961 × 2^20 = 1,007,681,536")
        self.cfg_span_min_var = tk.IntVar(value=int(round(self.cal_processor.span_min)))
        self.cfg_span_max_var = tk.IntVar(value=int(round(self.cal_processor.span_max)))
        self.cfg_step_threshold_var = tk.IntVar(value=int(round(self.cent_processor.step_threshold)))
        self.cfg_discard_var = tk.IntVar(value=int(self.cent_processor.discard_frames))
        self.cfg_steady_var = tk.IntVar(value=int(self.cent_processor.steady_points_max))
        # 修改16 261127-第3项: 第一次修调烧录取消四台阶(120g存在共振)，固定只测 2 台阶 (80/160g)
        init_step_mode = "2 (80/160g)"
        self.cent_processor.expected_step_counts = (2,)
        self.cfg_expected_steps_var = tk.StringVar(value=init_step_mode)
        self.cfg_expected_steps_var.trace_add("write", self._on_expected_steps_changed)

        self.cfg_physical_range_var.trace_add("write", self._on_range_changed)
        self.cfg_test_limit_var.trace_add("write", self._on_range_changed)

    def _on_expected_steps_changed(self, *args):
        # 第一次修调烧录固定 2 台阶 (80/160g)
        self.cent_processor.expected_step_counts = (2,)

    def _on_range_changed(self, *args):
        try:
            p_range = float(self.cfg_physical_range_var.get())
            t_limit = float(self.cfg_test_limit_var.get())
            if t_limit > 0:
                scale = p_range / t_limit
                self.cfg_scale_var.set(round(scale, 3))
                self.cal_processor.scale_factor = scale
        except Exception:
            pass

    def _setup_styles(self):
        """配置统一 ttk 样式：Tab 标题加粗与边框大标题加粗；统一按钮高度与 Notebook 无缝对齐"""
        style = ttk.Style()
        try:
            available = style.theme_names()
            if "vista" in available:
                style.theme_use("vista")
            elif "clam" in available:
                style.theme_use("clam")
        except Exception:
            pass

        # 紧凑按钮与输入框样式 (修改16-第7项: 按钮变小、上移 console 框、保证底部按钮始终可见)
        style.configure(".", font=FONT_BASE)
        style.configure("TLabel", font=FONT_BASE)
        style.configure("TButton", font=FONT_BTN, padding=(4, 0))
        style.configure("Pipeline.TButton", font=FONT_BTN, padding=(4, 0))
        style.configure("StopCapture.TButton", font=FONT_BTN, foreground="#37474F", padding=(4, 0))
        style.configure("TEntry", font=FONT_BTN, padding=(2, 1))
        style.configure("TCombobox", font=FONT_BTN)
        style.configure("TRadiobutton", font=FONT_BTN)
        style.configure("TLabelframe", padding=2)
        style.configure("TLabelframe.Label", font=FONT_BOLD)       # 边框大标题全部加粗 (需求 3)
        style.configure("Log.TLabelframe.Label", font=FONT_BOLD)   # 日志标题加粗
        style.configure("TNotebook", tabmargins=[0, 1, 2, 0])      # 消除 Notebook 左侧凹陷缩进 (需求 4)
        style.configure("TNotebook.Tab", font=FONT_BOLD, padding=(10, 3))  # 紧凑 Tab 标题
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#FFFFFF"), ("active", "#E0E0E0"), ("!selected", "#E0E0E0")],
            foreground=[("selected", "#1976D2"), ("active", "#212121"), ("!selected", "#616161")],
        )

    def _build_ui(self):
        """构建主界面"""
        # 1. 顶部批次工况与设备连接栏
        self._build_top_bar()

        # 2. 中部核心区域：5 独立 Tab 分页 (紧凑内边距，上移底部 Console)
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.X, expand=False, padx=6, pady=(2, 2))

        self.tab_c1 = ttk.Frame(self.notebook, padding=(4, 2))
        self.tab_c1_rw = ttk.Frame(self.notebook, padding=(4, 2))
        self.tab_c2 = ttk.Frame(self.notebook, padding=(4, 2))
        self.tab_c2_rw = ttk.Frame(self.notebook, padding=(4, 2))
        self.tab_settings = ttk.Frame(self.notebook, padding=(4, 2))

        self.notebook.add(self.tab_c1, text=f" {self._t('tab_c1')} ")
        self.notebook.add(self.tab_c1_rw, text=f" {self._t('tab_c1_rw')} ")
        self.notebook.add(self.tab_c2, text=f" {self._t('tab_c2')} ")
        self.notebook.add(self.tab_c2_rw, text=f" {self._t('tab_c2_rw')} ")
        self.notebook.add(self.tab_settings, text=f" {self._t('tab_cfg')} ")

        self._build_c1_tab()
        self._build_c1_rework_tab()
        self._build_c2_tab()
        self._build_c2_rework_tab()
        self._build_settings_tab()

        self.capture_buttons = [
            getattr(self, "btn_cap_c1_a1", None),
            getattr(self, "btn_cap_c1_a2", None),
            getattr(self, "btn_cap_c1_rw", None),
            getattr(self, "btn_cap_c2_a1", None),
            getattr(self, "btn_cap_c2_a2", None),
            getattr(self, "btn_cap_c2_rw", None),
        ]
        self.capture_buttons = [b for b in self.capture_buttons if b is not None]

        # 3. 底部状态与日志控制台
        self._build_bottom_bar()

    # =========================================================================
    # 顶部栏：批次号、3合1 CAN盒单按钮 (需求 3 & 需求 7 & 需求 12 删除语言切换)
    # =========================================================================
    def _build_top_bar(self):
        self.top_frame = ttk.LabelFrame(self.root, text=self._t("top_group"))
        self.top_frame.pack(fill=tk.X, padx=6, pady=(2, 2))

        # 批次号
        self.lbl_lot_title = ttk.Label(self.top_frame, text=self._t("lbl_lot"))
        self.lbl_lot = self.lbl_lot_title
        self.lbl_lot_title.grid(row=0, column=0, sticky=tk.W, padx=4, pady=2)
        ttk.Entry(self.top_frame, textvariable=self.lot_var, width=6).grid(row=0, column=1, sticky=tk.W, padx=4, pady=2)

        # 测试日期
        self.lbl_date_title = ttk.Label(self.top_frame, text=self._t("lbl_date"))
        self.lbl_date_title.grid(row=0, column=2, sticky=tk.W, padx=(10, 4), pady=2)
        ttk.Entry(self.top_frame, textvariable=self.date_var, width=10).grid(row=0, column=3, sticky=tk.W, padx=4, pady=2)

        ttk.Separator(self.top_frame, orient=tk.VERTICAL).grid(row=0, column=4, sticky=tk.NS, padx=(10, 8), pady=2)

        # 需求 7: 真正的 3合1 单按钮开闭切换
        self.btn_toggle_can = ttk.Button(
            self.top_frame,
            text=self._t("can_open"),
            command=self._on_toggle_can,
            width=12
        )
        self.btn_toggle_can.grid(row=0, column=5, sticky=tk.W, padx=4, pady=2)

        ttk.Separator(self.top_frame, orient=tk.VERTICAL).grid(row=0, column=6, sticky=tk.NS, padx=(10, 8), pady=2)

        # 修复问题10 & 二次独立计数: 一次与二次 Pass/Fail 分行独立展示，全部黑色加粗
        f_stats = ttk.Frame(self.top_frame)
        f_stats.grid(row=0, column=7, sticky=tk.W, padx=4, pady=1)

        # 第一行: 一次离心机统计
        ttk.Label(f_stats, text="[一次]", font=FONT_BOLD, foreground="#000000").grid(row=0, column=0, sticky=tk.W, padx=(2, 6))
        ttk.Label(f_stats, textvariable=self.stat_today_pass_var, font=FONT_BOLD, foreground="#000000").grid(row=0, column=1, sticky=tk.W, padx=(2, 8))
        ttk.Label(f_stats, textvariable=self.stat_today_fail_var, font=FONT_BOLD, foreground="#000000").grid(row=0, column=2, sticky=tk.W, padx=(2, 8))
        ttk.Separator(f_stats, orient=tk.VERTICAL).grid(row=0, column=3, rowspan=2, sticky=tk.NS, padx=6)
        ttk.Label(f_stats, textvariable=self.stat_all_pass_var, font=FONT_BOLD, foreground="#000000").grid(row=0, column=4, sticky=tk.W, padx=(2, 8))
        ttk.Label(f_stats, textvariable=self.stat_all_fail_var, font=FONT_BOLD, foreground="#000000").grid(row=0, column=5, sticky=tk.W, padx=(2, 6))

        # 第二行: 二次离心机独立统计 (与一次完全隔离，单独按芯片编号去重计数)
        ttk.Label(f_stats, text="[二次]", font=FONT_BOLD, foreground="#000000").grid(row=1, column=0, sticky=tk.W, padx=(2, 6))
        ttk.Label(f_stats, textvariable=self.stat_c2_today_pass_var, font=FONT_BOLD, foreground="#000000").grid(row=1, column=1, sticky=tk.W, padx=(2, 8))
        ttk.Label(f_stats, textvariable=self.stat_c2_today_fail_var, font=FONT_BOLD, foreground="#000000").grid(row=1, column=2, sticky=tk.W, padx=(2, 8))
        ttk.Label(f_stats, textvariable=self.stat_c2_all_pass_var, font=FONT_BOLD, foreground="#000000").grid(row=1, column=4, sticky=tk.W, padx=(2, 8))
        ttk.Label(f_stats, textvariable=self.stat_c2_all_fail_var, font=FONT_BOLD, foreground="#000000").grid(row=1, column=5, sticky=tk.W, padx=(2, 6))

    def refresh_top_yield(self):
        """需求 4 & 修改18-第2项 & 二次独立计数: 一次与二次分别按各自 Chip_Yield_Master.csv 按芯片编号去重统计 Pass/Fail"""
        try:
            date_str = self.date_var.get().strip()
            master_stats = self.consolidator.load_chip_yield_stats(date_str=date_str, centrifuge_id="Centrifuge1")
            if master_stats.get("has_master"):
                t_pass = int(master_stats.get("today_pass", 0))
                t_fail = int(master_stats.get("today_fail", 0))
                t_yield = float(master_stats.get("today_yield_rate", 0.0))
                all_pass = int(master_stats.get("all_pass", 0))
                all_fail = int(master_stats.get("all_fail", 0))
            else:
                lot_raw = self.lot_var.get().strip() or "1"
                lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
                dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge1")
                res_today = self.consolidator.load_daily_yield(dirs["daily_dir"], date_str)
                t_pass = res_today.get("total_pass", 0)
                t_fail = res_today.get("total_fail", 0)
                t_yield = res_today.get("yield_rate", 0.0)

                tot_p = 0
                tot_f = 0
                today_path = os.path.normcase(os.path.abspath(res_today.get("file_path", "")))
                c1_cons_root = os.path.join(self.data_root, "Centrifuge1", "Data_Consolidation")
                scan_root = c1_cons_root if os.path.exists(c1_cons_root) else self.data_root
                if os.path.exists(scan_root):
                    for dirpath, _, filenames in os.walk(scan_root):
                        for fn in filenames:
                            if fn.startswith("Daily_Yield_Stats_") and fn.endswith(".csv"):
                                full_p = os.path.normcase(os.path.abspath(os.path.join(dirpath, fn)))
                                if full_p != today_path:
                                    try:
                                        d_tag = fn[len("Daily_Yield_Stats_"):-4]
                                        hist_res = self.consolidator.load_daily_yield(dirpath, d_tag)
                                        tot_p += int(hist_res.get("total_pass", 0))
                                        tot_f += int(hist_res.get("total_fail", 0))
                                    except Exception:
                                        pass
                all_pass = t_pass + tot_p
                all_fail = t_fail + tot_f

            self.stat_today_pass_var.set(f"当日PASS: {t_pass}")
            self.stat_today_fail_var.set(f"当日FAIL: {t_fail}")
            self.stat_all_pass_var.set(f"全部PASS: {all_pass}")
            self.stat_all_fail_var.set(f"全部FAIL: {all_fail}")
            self.stat_today_yield_var.set(f"当日良率: {t_yield:.1f}%")

            # 二次离心机独立统计 (Centrifuge2/Data_Consolidation/Chip_Yield_Master.csv)
            c2_stats = self.consolidator.load_chip_yield_stats(date_str=date_str, centrifuge_id="Centrifuge2")
            c2_tp = int(c2_stats.get("today_pass", 0)) if c2_stats.get("has_master") else 0
            c2_tf = int(c2_stats.get("today_fail", 0)) if c2_stats.get("has_master") else 0
            c2_ap = int(c2_stats.get("all_pass", 0)) if c2_stats.get("has_master") else 0
            c2_af = int(c2_stats.get("all_fail", 0)) if c2_stats.get("has_master") else 0
            self.stat_c2_today_pass_var.set(f"二次当日PASS: {c2_tp}")
            self.stat_c2_today_fail_var.set(f"二次当日FAIL: {c2_tf}")
            self.stat_c2_all_pass_var.set(f"二次全部PASS: {c2_ap}")
            self.stat_c2_all_fail_var.set(f"二次全部FAIL: {c2_af}")
        except Exception as e:
            self.log(f"[良率刷新异常] {str(e)}")

    def _on_toggle_can(self):
        """需求 7: 点击打开后自动切换为关闭，再次点击自动切换为打开"""
        if not self.can_connected_var.get():
            self.log("[CAN盒] 正在连接 USBCANFD-200U 设备...")
            self.root.update_idletasks()
            is_ok, msg = self.can_collector.open_device()
            if is_ok:
                self.can_connected_var.set(True)
                self.btn_toggle_can.config(text=self._t("can_close"))
                self.log(f"[CAN盒就绪] {msg}")
                messagebox.showinfo("提示", self._t("can_opened_msg"))
            else:
                self.can_connected_var.set(False)
                self.btn_toggle_can.config(text=self._t("can_open"))
                self.log(f"[CAN盒异常] {msg}")
                messagebox.showerror("连接失败", f"无法打开 CAN 盒设备:\n{msg}")
        else:
            self.log("[CAN盒] 正在释放关闭 USBCANFD-200U 设备...")
            is_ok, msg = self.can_collector.close_device()
            self.can_connected_var.set(False)
            self.btn_toggle_can.config(text=self._t("can_open"))
            self.log(f"[CAN盒关闭] {msg}")
            messagebox.showinfo("提示", self._t("can_closed_msg"))

    def _apply_language(self):
        self.root.title(self._t("app_title"))
        self.top_frame.config(text=self._t("top_group"))
        self.lbl_lot_title.config(text=self._t("lbl_lot"))
        self.lbl_date_title.config(text=self._t("lbl_date"))

        if self.can_connected_var.get():
            self.btn_toggle_can.config(text=self._t("can_close"))
        else:
            self.btn_toggle_can.config(text=self._t("can_open"))

        self.notebook.tab(0, text=f" {self._t('tab_c1')} ")
        self.notebook.tab(1, text=f" {self._t('tab_c1_rw')} ")
        self.notebook.tab(2, text=f" {self._t('tab_c2')} ")
        self.notebook.tab(3, text=f" {self._t('tab_c2_rw')} ")
        self.notebook.tab(4, text=f" {self._t('tab_cfg')} ")

        if hasattr(self, "btn_cap_c1_a1") and not self.is_capturing_var.get():
            self.btn_cap_c1_a1.config(text=self._t("c1_step1_btn"))
            if hasattr(self, "btn_c1_idcheck_a1"):
                self.btn_c1_idcheck_a1.config(text=self._t("c1_idcheck_a1"))
            self.btn_c1_run_a1.config(text=self._t("c1_step2"))
            self.btn_cap_c1_a2.config(text=self._t("c1_step3_btn"))
            if hasattr(self, "btn_c1_idcheck_a2"):
                self.btn_c1_idcheck_a2.config(text=self._t("c1_idcheck_a2"))
            self.btn_c1_run_a2.config(text=self._t("c1_step4"))
            self.btn_c1_run_cal.config(text=self._t("c1_step5"))
            self.btn_c1_clear.config(text=self._t("btn_reset"))

        if hasattr(self, "btn_cap_c1_rw") and not self.is_capturing_var.get():
            self.btn_cap_c1_rw.config(text=self._t("c1_rw_step2_btn"))
            self.btn_c1_run_rw.config(text=self._t("c1_rw_step3"))
            self.btn_c1_rw_clear.config(text=self._t("btn_reset"))

        if hasattr(self, "btn_cap_c2_a1") and not self.is_capturing_var.get():
            self.btn_cap_c2_a1.config(text=self._t("c2_step1_btn"))
            if hasattr(self, "btn_c2_idcheck_a1"):
                self.btn_c2_idcheck_a1.config(text=self._t("c2_idcheck_a1"))
            if hasattr(self, "btn_c2_run_a1"):
                self.btn_c2_run_a1.config(text=self._t("c2_single_a1"))
            self.btn_cap_c2_a2.config(text=self._t("c2_step2_btn"))
            if hasattr(self, "btn_c2_idcheck_a2"):
                self.btn_c2_idcheck_a2.config(text=self._t("c2_idcheck_a2"))
            if hasattr(self, "btn_c2_run_a2"):
                self.btn_c2_run_a2.config(text=self._t("c2_single_a2"))
            self.btn_c2_run.config(text=self._t("c2_step3"))
            self.btn_c2_export.config(text=self._t("c2_step4"))
            self.btn_c2_clear.config(text=self._t("btn_reset"))

        if hasattr(self, "btn_cap_c2_rw") and not self.is_capturing_var.get():
            self.btn_cap_c2_rw.config(text=self._t("c2_rw_step2_btn"))
            self.btn_c2_run_rw.config(text=self._t("c2_rw_step3"))
            self.btn_c2_rw_clear.config(text=self._t("btn_reset"))

        if hasattr(self, "lbl_tip_c1"):
            self.lbl_tip_c1.config(text=self._t("tip_c1"))
        if hasattr(self, "lbl_tip_c2"):
            self.lbl_tip_c2.config(text=self._t("tip_c2"))
        if hasattr(self, "bottom_frame"):
            self.bottom_frame.config(text=self._t("log_group"))

    # =========================================================================
    # TAB 1: 第一次离心机 (左右两栏并列：左侧数据采集处理，右侧22通道矩阵)
    # =========================================================================
    def _build_c1_tab(self):
        f = self.tab_c1

        # 修复问题10: 22通道矩阵停靠在右侧占约1/3区域，固定宽度不拉伸
        self.c1_channel_matrix = ChannelMatrixWidget(f, title=" 22 通道工装器件矩阵 (第一次离心机) ")
        self.c1_channel_matrix.pack(side=tk.RIGHT, fill=tk.Y, expand=False, padx=(4, 6), pady=2)

        # 左侧数据采集处理区域
        f_left = ttk.LabelFrame(f, text=" 数据采集处理区域 ")
        f_left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 4), pady=2)

        self.lbl_tip_c1 = ttk.Label(f_left, text=self._t("tip_c1"), foreground="#455A64", font=FONT_BTN)
        self.lbl_tip_c1.pack(anchor=tk.W, padx=6, pady=(1, 2))

        grid_f = ttk.Frame(f_left)
        grid_f.pack(anchor=tk.W, padx=6, pady=1)

        # 列 1 严格锁定为 width=36 按钮实际宽度 (不设多余 minsize)，列 2 weight=1 吸收 columnspan=2 余量，确保浏览框与上下按钮 100% 齐平不凸出
        grid_f.columnconfigure(0, weight=0, minsize=22)
        grid_f.columnconfigure(1, weight=0)
        grid_f.columnconfigure(2, weight=1, minsize=95)

        # ① Axis1 数据采集
        ttk.Label(grid_f, text="①", width=3, anchor=tk.CENTER).grid(row=0, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_cap_c1_a1 = ttk.Button(grid_f, text=self._t("c1_step1_btn"), command=lambda: self._start_live_capture("c1_axis1"), style="Pipeline.TButton", width=36)
        self.btn_cap_c1_a1.grid(row=0, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_cap1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_cap1_ind.grid(row=0, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # Axis1 文件框 浏览 (width=10 + sticky="ew" 与上下 width=36 按钮左右边完全齐平)
        f_c1_a1_file = ttk.Frame(grid_f)
        f_c1_a1_file.grid(row=1, column=1, sticky="ew", padx=2, pady=1)
        ttk.Entry(f_c1_a1_file, textvariable=self.c1_axis1_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_a1_file, text=self._t("btn_browse"), command=self._c1_select_axis1, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # 修改16-第2项: 数据解析上方新增 ID Check 按钮 (仅检查器件ID，不检查台阶，ID有器件则正常)
        ttk.Label(grid_f, text="ID", width=3, anchor=tk.CENTER).grid(row=2, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c1_idcheck_a1 = ttk.Button(
            grid_f,
            text=self._t("c1_idcheck_a1"),
            command=lambda: self._run_id_check("Centrifuge1", "Axis1"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c1_idcheck_a1.grid(row=2, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_id1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_id1_ind.grid(row=2, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # ② Axis1 数据解析
        ttk.Label(grid_f, text="②", width=3, anchor=tk.CENTER).grid(row=3, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c1_run_a1 = ttk.Button(grid_f, text=self._t("c1_step2"), command=self._c1_run_axis1, style="Pipeline.TButton", width=36)
        self.btn_c1_run_a1.grid(row=3, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_run1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_run1_ind.grid(row=3, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # ③ Axis2 数据采集
        ttk.Label(grid_f, text="③", width=3, anchor=tk.CENTER).grid(row=4, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_cap_c1_a2 = ttk.Button(grid_f, text=self._t("c1_step3_btn"), command=lambda: self._start_live_capture("c1_axis2"), style="Pipeline.TButton", width=36)
        self.btn_cap_c1_a2.grid(row=4, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_cap2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_cap2_ind.grid(row=4, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # Axis2 文件框 浏览 (sticky="ew" 与上方按钮完全对齐)
        f_c1_a2_file = ttk.Frame(grid_f)
        f_c1_a2_file.grid(row=5, column=1, sticky="ew", padx=2, pady=1)
        ttk.Entry(f_c1_a2_file, textvariable=self.c1_axis2_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_a2_file, text=self._t("btn_browse"), command=self._c1_select_axis2, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # 修改16-第2项: Axis2 数据解析上方新增 ID Check 按钮
        ttk.Label(grid_f, text="ID", width=3, anchor=tk.CENTER).grid(row=6, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c1_idcheck_a2 = ttk.Button(
            grid_f,
            text=self._t("c1_idcheck_a2"),
            command=lambda: self._run_id_check("Centrifuge1", "Axis2"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c1_idcheck_a2.grid(row=6, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_id2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_id2_ind.grid(row=6, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # ④ Axis2 数据解析
        ttk.Label(grid_f, text="④", width=3, anchor=tk.CENTER).grid(row=7, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c1_run_a2 = ttk.Button(grid_f, text=self._t("c1_step4"), command=self._c1_run_axis2, style="Pipeline.TButton", width=36)
        self.btn_c1_run_a2.grid(row=7, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_run2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_run2_ind.grid(row=7, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 修改16 261127-第3项: 第一次修调烧录取消四台阶(120g存在共振)，固定只测 2 台阶 (80/160g)
        f_c1_steps = ttk.Frame(grid_f)
        f_c1_steps.grid(row=8, column=1, columnspan=2, sticky="w", padx=2, pady=1)
        ttk.Label(f_c1_steps, text="合理台阶数门禁:", font=FONT_BTN).pack(side=tk.LEFT, padx=(0, 4))
        self.c1_expected_steps_combo = ttk.Combobox(
            f_c1_steps,
            textvariable=self.cfg_expected_steps_var,
            values=["2 (80/160g)"],
            state="readonly",
            width=18,
        )
        self.c1_expected_steps_combo.pack(side=tk.LEFT)

        # 修复问题13 & 15(第4项): ⑤ 双轴合流标定前选择 ProcessedData2_Axis1/Axis2，文件框与上方按钮严格对齐
        f_c1_p2_a1 = ttk.Frame(grid_f)
        f_c1_p2_a1.grid(row=9, column=1, sticky="ew", padx=2, pady=1)
        ttk.Label(f_c1_p2_a1, text="P2_A1:", width=6, font=FONT_BTN).pack(side=tk.LEFT)
        ttk.Entry(f_c1_p2_a1, textvariable=self.c1_proc2_axis1_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_p2_a1, text=self._t("btn_browse"), command=self._c1_select_proc2_axis1, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        f_c1_p2_a2 = ttk.Frame(grid_f)
        f_c1_p2_a2.grid(row=10, column=1, sticky="ew", padx=2, pady=1)
        ttk.Label(f_c1_p2_a2, text="P2_A2:", width=6, font=FONT_BTN).pack(side=tk.LEFT)
        ttk.Entry(f_c1_p2_a2, textvariable=self.c1_proc2_axis2_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_p2_a2, text=self._t("btn_browse"), command=self._c1_select_proc2_axis2, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # ⑤ 双轴合流标定 (基于 ProcessedData2_Axis1 + ProcessedData2_Axis2)
        ttk.Label(grid_f, text="⑤", width=3, anchor=tk.CENTER).grid(row=11, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c1_run_cal = ttk.Button(grid_f, text=self._t("c1_step5"), command=self._c1_run_consolidation, style="Pipeline.TButton", width=36)
        self.btn_c1_run_cal.grid(row=11, column=1, sticky="ew", padx=2, pady=1)
        self.step_c1_cal_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_cal_ind.grid(row=11, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 重置按钮 (完全统一长宽)
        self.btn_c1_clear = ttk.Button(grid_f, text=self._t("btn_reset"), command=self._c1_clear_paths, style="Pipeline.TButton", width=36)
        self.btn_c1_clear.grid(row=12, column=1, sticky="ew", padx=2, pady=(2, 1))

    # =========================================================================
    # TAB 2: 第一次离心机补测 (左右两栏并列：左侧补测处理，右侧22通道矩阵)
    # =========================================================================
    def _build_c1_rework_tab(self):
        f = self.tab_c1_rw

        # 修复问题10: 22通道矩阵停靠在右侧占约1/3区域，固定宽度不拉伸
        self.c1_rw_channel_matrix = ChannelMatrixWidget(f, title=" 22 通道工装器件矩阵 (第一次离心机补测) ")
        self.c1_rw_channel_matrix.pack(side=tk.RIGHT, fill=tk.Y, expand=False, padx=(4, 6), pady=2)

        # 补测数据处理区域
        f_left = ttk.LabelFrame(f, text=" 补测数据处理区域 ")
        f_left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 4), pady=2)

        grid_f = ttk.Frame(f_left)
        grid_f.pack(anchor=tk.W, padx=6, pady=(4, 4))

        # 列 1 严格锁定为 width=36 按钮实际宽度，列 2 weight=1 吸收说明行余量，确保浏览框与上下按钮齐平不凸出
        grid_f.columnconfigure(0, weight=0, minsize=24)
        grid_f.columnconfigure(1, weight=0)
        grid_f.columnconfigure(2, weight=1, minsize=100)

        # ① 待复测清单 (CSV)
        ttk.Label(grid_f, text="①", width=3, anchor=tk.CENTER).grid(row=0, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        f_c1_rw_file = ttk.Frame(grid_f)
        self.f_c1_rw_file = f_c1_rw_file
        f_c1_rw_file.grid(row=0, column=1, sticky="ew", padx=2, pady=3)
        ttk.Entry(f_c1_rw_file, textvariable=self.c1_rework_list_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_rw_file, text=self._t("btn_browse"), command=self._c1_select_rework_list, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)
        self.step_c1_rw_1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_rw_1_ind.grid(row=0, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # 修改18-第2项: 删除复测批次的正负向手动选择，自动按芯片编号/工装极性识别并核对更新 Pass/Fail 总表
        f_rw_tip = ttk.Frame(grid_f)
        f_rw_tip.grid(row=1, column=1, columnspan=2, sticky="w", padx=2, pady=3)
        ttk.Label(
            f_rw_tip,
            text="自动识别复测极性，并按芯片编号核对更新 Pass/Fail 总表 (覆盖最新日期结果，不重复计数)",
            foreground="#546E7A",
        ).pack(side=tk.LEFT)

        # ② 补测 CAN 数据采集
        ttk.Label(grid_f, text="②", width=3, anchor=tk.CENTER).grid(row=2, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        self.btn_cap_c1_rw = ttk.Button(grid_f, text=self._t("c1_rw_step2_btn"), command=lambda: self._start_live_capture("c1_rework"), style="Pipeline.TButton", width=36)
        self.btn_cap_c1_rw.grid(row=2, column=1, sticky="ew", padx=2, pady=3)
        self.step_c1_rw_2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_rw_2_ind.grid(row=2, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # 补测 CAN 文件框 浏览
        f_c1_rw_can = ttk.Frame(grid_f)
        f_c1_rw_can.grid(row=3, column=1, sticky="ew", padx=2, pady=2)
        ttk.Entry(f_c1_rw_can, textvariable=self.c1_rework_can_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c1_rw_can, text=self._t("btn_browse"), command=self._c1_select_rework_can, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # ③ 执行补测数据缝合
        ttk.Label(grid_f, text="③", width=3, anchor=tk.CENTER).grid(row=4, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        self.btn_c1_run_rw = ttk.Button(grid_f, text=self._t("c1_rw_step3"), command=self._c1_run_rework, style="Pipeline.TButton", width=36)
        self.btn_c1_run_rw.grid(row=4, column=1, sticky="ew", padx=2, pady=3)
        self.step_c1_rw_3_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c1_rw_3_ind.grid(row=4, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # 重置按钮 (完全统一长宽)
        self.btn_c1_rw_clear = ttk.Button(grid_f, text=self._t("btn_reset"), command=self._c1_clear_rework_paths, style="Pipeline.TButton", width=36)
        self.btn_c1_rw_clear.grid(row=5, column=1, sticky="ew", padx=2, pady=(8, 2))

    # =========================================================================
    # TAB 3: 第二次离心机性能测试 (左右两栏并列：左侧数据采集处理，右侧22通道矩阵)
    # =========================================================================
    def _build_c2_tab(self):
        f = self.tab_c2

        # 修复问题10: 22通道矩阵停靠在右侧占约1/3区域，固定宽度不拉伸
        self.c2_channel_matrix = ChannelMatrixWidget(f, title=" 22 通道工装器件矩阵 (第二次离心机性能测试) ")
        self.c2_channel_matrix.pack(side=tk.RIGHT, fill=tk.Y, expand=False, padx=(4, 6), pady=2)

        # 数据采集处理区域
        f_left = ttk.LabelFrame(f, text=" 数据采集处理区域 ")
        f_left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 4), pady=2)

        self.lbl_tip_c2 = ttk.Label(f_left, text=self._t("tip_c2"), foreground="#455A64", font=FONT_BTN)
        self.lbl_tip_c2.pack(anchor=tk.W, padx=6, pady=(1, 2))

        grid_f = ttk.Frame(f_left)
        grid_f.pack(anchor=tk.W, padx=6, pady=1)

        # 列 1 严格锁定为 width=36 按钮实际宽度，列 2 weight=1 吸收 f_param 跨列余量，彻底消除浏览框凸出
        grid_f.columnconfigure(0, weight=0, minsize=22)
        grid_f.columnconfigure(1, weight=0)
        grid_f.columnconfigure(2, weight=1, minsize=95)

        # ① Axis1 验证数据采集 (160g)
        ttk.Label(grid_f, text="①", width=3, anchor=tk.CENTER).grid(row=0, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_cap_c2_a1 = ttk.Button(grid_f, text=self._t("c2_step1_btn"), command=lambda: self._start_live_capture("c2_axis1"), style="Pipeline.TButton", width=36)
        self.btn_cap_c2_a1.grid(row=0, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_cap1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_cap1_ind.grid(row=0, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # Axis1 文件框 浏览 (width=10 + sticky="ew" 与上下 width=36 按钮左右边完全齐平)
        f_c2_a1_file = ttk.Frame(grid_f)
        self.f_c2_a1_file = f_c2_a1_file
        f_c2_a1_file.grid(row=1, column=1, sticky="ew", padx=2, pady=1)
        ttk.Entry(f_c2_a1_file, textvariable=self.c2_axis1_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c2_a1_file, text=self._t("btn_browse"), command=self._c2_select_axis1, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # 修改16-第2项: Axis1 数据解析上方新增 ID Check 按钮
        ttk.Label(grid_f, text="ID", width=3, anchor=tk.CENTER).grid(row=2, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_idcheck_a1 = ttk.Button(
            grid_f,
            text=self._t("c2_idcheck_a1"),
            command=lambda: self._run_id_check("Centrifuge2", "Axis1"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c2_idcheck_a1.grid(row=2, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_id1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_id1_ind.grid(row=2, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 修改16-第1项: ② Axis1 一次测试数据处理 (160g 单台阶)
        ttk.Label(grid_f, text="②", width=3, anchor=tk.CENTER).grid(row=3, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_run_a1 = ttk.Button(
            grid_f,
            text=self._t("c2_single_a1"),
            command=lambda: self._c2_run_single_axis("Axis1"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c2_run_a1.grid(row=3, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_run1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_run1_ind.grid(row=3, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # ③ Axis2 验证数据采集 (160g)
        ttk.Label(grid_f, text="③", width=3, anchor=tk.CENTER).grid(row=4, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_cap_c2_a2 = ttk.Button(grid_f, text=self._t("c2_step2_btn"), command=lambda: self._start_live_capture("c2_axis2"), style="Pipeline.TButton", width=36)
        self.btn_cap_c2_a2.grid(row=4, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_cap2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_cap2_ind.grid(row=4, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # Axis2 文件框 浏览
        f_c2_a2_file = ttk.Frame(grid_f)
        self.f_c2_a2_file = f_c2_a2_file
        f_c2_a2_file.grid(row=5, column=1, sticky="ew", padx=2, pady=1)
        ttk.Entry(f_c2_a2_file, textvariable=self.c2_axis2_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c2_a2_file, text=self._t("btn_browse"), command=self._c2_select_axis2, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # 修改16-第2项: Axis2 数据解析上方新增 ID Check 按钮
        ttk.Label(grid_f, text="ID", width=3, anchor=tk.CENTER).grid(row=6, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_idcheck_a2 = ttk.Button(
            grid_f,
            text=self._t("c2_idcheck_a2"),
            command=lambda: self._run_id_check("Centrifuge2", "Axis2"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c2_idcheck_a2.grid(row=6, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_id2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_id2_ind.grid(row=6, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 修改16-第1项: ④ Axis2 一次测试数据处理 (160g 单台阶)
        ttk.Label(grid_f, text="④", width=3, anchor=tk.CENTER).grid(row=7, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_run_a2 = ttk.Button(
            grid_f,
            text=self._t("c2_single_a2"),
            command=lambda: self._c2_run_single_axis("Axis2"),
            style="Pipeline.TButton",
            width=36,
        )
        self.btn_c2_run_a2.grid(row=7, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_run2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_run2_ind.grid(row=7, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 算法指标与拟合参数 (紧凑两列布局，避免二次烧录 160g 页面纵向过高)
        f_param = ttk.Frame(grid_f)
        f_param.grid(row=8, column=1, columnspan=2, sticky="w", padx=2, pady=1)

        PARAM_INPUT_WIDTH = 12

        # 第0行: 零偏正/负阈值
        ttk.Label(f_param, text=self._t("c2_zero_p"), font=FONT_BTN).grid(row=0, column=0, sticky=tk.W, padx=2, pady=1)
        self.entry_c2_zero_p = ttk.Entry(f_param, textvariable=self.c2_zero_p_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_zero_p.grid(row=0, column=1, sticky=tk.W, padx=2, pady=1)

        ttk.Label(f_param, text=self._t("c2_zero_n"), font=FONT_BTN).grid(row=0, column=2, sticky=tk.W, padx=(8, 2), pady=1)
        self.entry_c2_zero_n = ttk.Entry(f_param, textvariable=self.c2_zero_n_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_zero_n.grid(row=0, column=3, sticky=tk.W, padx=2, pady=1)

        # 第1行: 步进模式 + 固定步长
        ttk.Label(f_param, text=self._t("c2_step_mode"), font=FONT_BTN).grid(row=1, column=0, sticky=tk.W, padx=2, pady=1)
        self.c2_mode_combo = ttk.Combobox(
            f_param,
            textvariable=self.c2_step_mode_display_var,
            values=[self._t("mode_custom"), self._t("mode_fixed")],
            state="readonly",
            width=PARAM_INPUT_WIDTH
        )
        self.c2_mode_combo.grid(row=1, column=1, sticky=tk.W, padx=2, pady=1)
        self.c2_mode_combo.bind("<<ComboboxSelected>>", self._on_c2_mode_selected)

        ttk.Label(f_param, text=self._t("c2_fixed_step"), font=FONT_BTN).grid(row=1, column=2, sticky=tk.W, padx=(8, 2), pady=1)
        self.entry_c2_fixed_step = ttk.Entry(f_param, textvariable=self.c2_fixed_step_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_fixed_step.grid(row=1, column=3, sticky=tk.W, padx=2, pady=1)

        # 第2行: 自定义序列 (仅 160g 单台阶: 默认 -160 160)
        ttk.Label(f_param, text=self._t("c2_custom_seq"), font=FONT_BTN).grid(row=2, column=0, sticky=tk.W, padx=2, pady=1)
        self.entry_c2_custom_seq = ttk.Entry(f_param, textvariable=self.c2_custom_seq_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_custom_seq.grid(row=2, column=1, sticky=tk.W, padx=2, pady=1)
        ttk.Label(f_param, text="(默认: -160 160，仅测160g)", foreground="#78909C", font=FONT_BTN).grid(row=2, column=2, columnspan=2, sticky=tk.W, padx=(8, 2), pady=1)

        # 第3行 (修改19-第2/4项): 160g 偏离零位目标阈值与允许偏差 (默认 320 ± 5 LSB，超出判 Fail)
        ttk.Label(f_param, text="160g目标(LSB):", font=FONT_BTN).grid(row=3, column=0, sticky=tk.W, padx=2, pady=1)
        self.entry_c2_target_160g = ttk.Entry(f_param, textvariable=self.c2_target_160g_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_target_160g.grid(row=3, column=1, sticky=tk.W, padx=2, pady=1)

        ttk.Label(f_param, text="允许偏差(±LSB):", font=FONT_BTN).grid(row=3, column=2, sticky=tk.W, padx=(8, 2), pady=1)
        self.entry_c2_tol_160g = ttk.Entry(f_param, textvariable=self.c2_tol_160g_var, width=PARAM_INPUT_WIDTH)
        self.entry_c2_tol_160g.grid(row=3, column=3, sticky=tk.W, padx=2, pady=1)

        # ⑤ 执行双轴验证处理 (160g)
        ttk.Label(grid_f, text="⑤", width=3, anchor=tk.CENTER).grid(row=9, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_run = ttk.Button(grid_f, text=self._t("c2_step3"), command=self._c2_run_processing, style="Pipeline.TButton", width=36)
        self.btn_c2_run.grid(row=9, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_proc_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_proc_ind.grid(row=9, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # ⑥ 导出整合测试报表
        ttk.Label(grid_f, text="⑥", width=3, anchor=tk.CENTER).grid(row=10, column=0, sticky=tk.W, padx=(0, 3), pady=1)
        self.btn_c2_export = ttk.Button(grid_f, text=self._t("c2_step4"), command=self._c2_export_integration, style="Pipeline.TButton", width=36)
        self.btn_c2_export.grid(row=10, column=1, sticky="ew", padx=2, pady=1)
        self.step_c2_exp_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_exp_ind.grid(row=10, column=2, sticky=tk.W, padx=(6, 2), pady=1)

        # 重置按钮 (完全统一长宽)
        self.btn_c2_clear = ttk.Button(grid_f, text=self._t("btn_reset"), command=self._c2_clear_paths, style="Pipeline.TButton", width=36)
        self.btn_c2_clear.grid(row=11, column=1, sticky="ew", padx=2, pady=(2, 1))

    def _on_c2_mode_selected(self, event=None):
        val = self.c2_step_mode_display_var.get()
        if "自定义" in val or "Custom" in val:
            self.c2_step_mode_var.set("custom_sequence")
        else:
            self.c2_step_mode_var.set("fixed_step")

    # =========================================================================
    # TAB 4: 第二次离心机补测 (左右两栏并列：左侧补测处理，右侧22通道矩阵)
    # =========================================================================
    def _build_c2_rework_tab(self):
        f = self.tab_c2_rw

        # 修复问题10: 22通道矩阵停靠在右侧占约1/3区域，固定宽度不拉伸
        self.c2_rw_channel_matrix = ChannelMatrixWidget(f, title=" 22 通道工装器件矩阵 (第二次离心机补测) ")
        self.c2_rw_channel_matrix.pack(side=tk.RIGHT, fill=tk.Y, expand=False, padx=(4, 6), pady=2)

        # 补测数据处理区域
        f_left = ttk.LabelFrame(f, text=" 补测数据处理区域 ")
        f_left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 4), pady=2)

        grid_f = ttk.Frame(f_left)
        grid_f.pack(anchor=tk.W, padx=6, pady=(4, 4))

        # 列 1 严格锁定为 width=36 按钮实际宽度，列 2 weight=1 吸收说明行余量，确保浏览框与上下按钮齐平不凸出
        grid_f.columnconfigure(0, weight=0, minsize=24)
        grid_f.columnconfigure(1, weight=0)
        grid_f.columnconfigure(2, weight=1, minsize=100)

        # ① C2 待复测清单 (CSV)
        ttk.Label(grid_f, text="①", width=3, anchor=tk.CENTER).grid(row=0, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        f_c2_rw_file = ttk.Frame(grid_f)
        self.f_c2_rw_file = f_c2_rw_file
        f_c2_rw_file.grid(row=0, column=1, sticky="ew", padx=2, pady=3)
        ttk.Entry(f_c2_rw_file, textvariable=self.c2_rework_list_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c2_rw_file, text=self._t("btn_browse"), command=self._c2_select_rework_list, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)
        self.step_c2_rw_1_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_rw_1_ind.grid(row=0, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # 修改18-第2项: 删除复测批次的正负向手动选择，自动按工装与实测极性识别并同步更新总表
        f_rw2_tip = ttk.Frame(grid_f)
        f_rw2_tip.grid(row=1, column=1, columnspan=2, sticky="w", padx=2, pady=3)
        ttk.Label(
            f_rw2_tip,
            text="自动识别复测极性并按 160g 偏离零位阈值 (默认320±5 LSB) 判定闭环",
            foreground="#546E7A",
        ).pack(side=tk.LEFT)

        # ② C2 补测 CAN 数据采集 (统一 width=36)
        ttk.Label(grid_f, text="②", width=3, anchor=tk.CENTER).grid(row=2, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        self.btn_cap_c2_rw = ttk.Button(grid_f, text=self._t("c2_rw_step2_btn"), command=lambda: self._start_live_capture("c2_rework"), style="Pipeline.TButton", width=36)
        self.btn_cap_c2_rw.grid(row=2, column=1, sticky="ew", padx=2, pady=3)
        self.step_c2_rw_2_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_rw_2_ind.grid(row=2, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # C2 补测 CAN 文件框 浏览
        f_c2_rw_can = ttk.Frame(grid_f)
        f_c2_rw_can.grid(row=3, column=1, sticky="ew", padx=2, pady=2)
        ttk.Entry(f_c2_rw_can, textvariable=self.c2_rework_can_path_var, width=10).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(f_c2_rw_can, text=self._t("btn_browse"), command=self._c2_select_rework_can, style="Pipeline.TButton", width=8).pack(side=tk.RIGHT)

        # ③ 执行补测数据缝合与校验闭环归档 (统一 width=36)
        ttk.Label(grid_f, text="③", width=3, anchor=tk.CENTER).grid(row=4, column=0, sticky=tk.W, padx=(0, 4), pady=3)
        self.btn_c2_run_rw = ttk.Button(grid_f, text=self._t("c2_rw_step3"), command=self._c2_run_rework, style="Pipeline.TButton", width=36)
        self.btn_c2_run_rw.grid(row=4, column=1, sticky="ew", padx=2, pady=3)
        self.step_c2_rw_3_ind = StepIndicator(grid_f, initial_text=self._t("step_pending"))
        self.step_c2_rw_3_ind.grid(row=4, column=2, sticky=tk.W, padx=(8, 2), pady=3)

        # 重置按钮 (完全统一长宽)
        self.btn_c2_rw_clear = ttk.Button(grid_f, text=self._t("btn_reset"), command=self._c2_clear_rework_paths, style="Pipeline.TButton", width=36)
        self.btn_c2_rw_clear.grid(row=5, column=1, sticky="ew", padx=2, pady=(8, 2))

    # =========================================================================
    # TAB 5: 系统与门禁参数配置 (需求 6: 删去稳态采样提取策略；需求 7: 统一字体与整数显示)
    # =========================================================================
    def _build_settings_tab(self):
        box = self.tab_settings

        ttk.Label(box, text=self._t("cfg_p_range")).grid(row=0, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_physical_range_var, width=10).grid(row=0, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(可修改，默认 240g)").grid(row=0, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_t_limit")).grid(row=1, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_test_limit_var, width=10).grid(row=1, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(可修改，默认 160g)").grid(row=1, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_scale")).grid(row=2, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_scale_var, width=10, state="readonly").grid(row=2, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(只读项: 自动联动计算)").grid(row=2, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_core_formula")).grid(row=3, column=0, sticky=tk.W, padx=5, pady=4)
        self.cfg_formula_entry = ttk.Entry(box, textvariable=self.cfg_core_formula_var, width=26, state="readonly")
        self.cfg_formula_entry.grid(row=3, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(只读项: 961 × 2^20 标定分子)").grid(row=3, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_span_min")).grid(row=4, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_span_min_var, width=10).grid(row=4, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(默认 600)").grid(row=4, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_span_max")).grid(row=5, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_span_max_var, width=10).grid(row=5, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(默认 3600)").grid(row=5, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text=self._t("cfg_step_th")).grid(row=6, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_step_threshold_var, width=10).grid(row=6, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(默认 100 LSB)").grid(row=6, column=2, sticky=tk.W, padx=6, pady=4)

        # 需求 6: 删去 稳态采样提取策略 这一行

        ttk.Label(box, text=self._t("cfg_discard")).grid(row=7, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Entry(box, textvariable=self.cfg_discard_var, width=10).grid(row=7, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(默认 30 帧)").grid(row=7, column=2, sticky=tk.W, padx=6, pady=4)

        ttk.Label(box, text="预期合理台阶数门禁:").grid(row=8, column=0, sticky=tk.W, padx=5, pady=4)
        ttk.Combobox(
            box,
            textvariable=self.cfg_expected_steps_var,
            values=["2 (80/160g)"],
            state="readonly",
            width=20,
        ).grid(row=8, column=1, sticky=tk.W, padx=5, pady=4)
        ttk.Label(box, text="(120g共振已取消四台阶，固定 80/160g 双台阶)").grid(row=8, column=2, sticky=tk.W, padx=6, pady=4)

        btn_save = ttk.Button(box, text=self._t("btn_save_cfg"), command=self._save_settings, width=24)
        btn_save.grid(row=9, column=0, columnspan=2, padx=5, pady=10, sticky=tk.W)

    # =========================================================================
    # 底部公共区域：日志标题加粗 (需求 1)
    # =========================================================================
    def _build_bottom_bar(self):
        # 需求 1 & 修改16-第7项: 先固定底部操作按钮栏 (side=BOTTOM) 再展开 Console，确保底部打开文件夹与批量修改TXT按钮永不裁切
        self.bottom_frame = ttk.LabelFrame(self.root, text=self._t("log_group"), style="Log.TLabelframe")
        self.bottom_frame.pack(fill=tk.BOTH, expand=True, padx=6, pady=(1, 4))

        f_actions = ttk.Frame(self.bottom_frame)
        f_actions.pack(side=tk.BOTTOM, fill=tk.X, pady=(2, 1))

        ttk.Button(f_actions, text=self._t("btn_open_c1_dir"), command=lambda: self._open_directory("Centrifuge1"), width=18).pack(side=tk.LEFT, padx=3)
        ttk.Button(f_actions, text=self._t("btn_open_c2_dir"), command=lambda: self._open_directory("Centrifuge2"), width=18).pack(side=tk.LEFT, padx=3)
        ttk.Button(f_actions, text=self._t("btn_open_mtp_dir"), command=lambda: self._open_directory("MTP_DATA"), width=18).pack(side=tk.LEFT, padx=3)
        self.btn_batch_patch_reg = ttk.Button(
            f_actions,
            text="批量修改寄存器TXT",
            command=self._open_register_patch_dialog,
            width=18,
        )
        self.btn_batch_patch_reg.pack(side=tk.LEFT, padx=3)
        self.btn_symmetric_recalc_reg = ttk.Button(
            f_actions,
            text="对称归零重算TXT",
            command=self._open_symmetric_recalc_dialog,
            width=18,
        )
        self.btn_symmetric_recalc_reg.pack(side=tk.LEFT, padx=3)
        ttk.Button(f_actions, text=self._t("btn_clear_log"), command=self._clear_console, width=14).pack(side=tk.RIGHT, padx=3)

        # 删去系统执行状态条 (进度条与状态标签)，Console 自适应填充剩余高度
        self.console = ScrolledText(
            self.bottom_frame,
            wrap=tk.WORD,
            state="disabled",
            height=5,
            font=FONT_CONSOLE,
            bg="#FFFFFF",
            fg="#263238",
            relief=tk.SOLID,
            borderwidth=1,
            padx=5,
            pady=3
        )
        self.console.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(1, 2))

    # =========================================================================
    # 线程安全调度机制
    # =========================================================================
    def log(self, msg: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.log_queue.put(f"[{ts}] {msg}\n")

    def dispatch_to_main(self, func, *args, **kwargs):
        self.callback_queue.put((func, args, kwargs))

    def _start_polling(self):
        lines = []
        while not self.log_queue.empty():
            try:
                lines.append(self.log_queue.get_nowait())
            except queue.Empty:
                break
        if lines:
            self.console.configure(state="normal")
            self.console.insert(tk.END, "".join(lines))
            self.console.see(tk.END)
            self.console.configure(state="disabled")

        while not self.callback_queue.empty():
            try:
                func, args, kwargs = self.callback_queue.get_nowait()
                func(*args, **kwargs)
            except queue.Empty:
                break
            except Exception as cb_err:
                self.log(f"[主线程执行异常] {str(cb_err)}")

        self.root.after(50, self._start_polling)

    def _clear_console(self):
        self.console.configure(state="normal")
        self.console.delete(1.0, tk.END)
        self.console.configure(state="disabled")

    def _open_directory(self, folder_name: str):
        target_path = os.path.join(self.data_root, folder_name)
        if os.path.exists(target_path):
            os.startfile(target_path)
            self.log(f"[快捷直达] 正在打开目录: {target_path}")
        elif os.path.exists(self.data_root):
            os.startfile(self.data_root)
            self.log(f"[快捷直达] 正在打开根目录: {self.data_root}")
        else:
            messagebox.showinfo("提示", f"数据目录尚不存在: {target_path}")

    def _save_settings(self):
        try:
            p_range = float(self.cfg_physical_range_var.get())
            t_limit = float(self.cfg_test_limit_var.get())
            if t_limit <= 0:
                raise ValueError("离心机测试量程上限必须大于 0！")

            scale = p_range / t_limit
            self.cfg_scale_var.set(round(scale, 3))
            self.cal_processor.scale_factor = scale
            self.cal_processor.span_min = float(self.cfg_span_min_var.get())
            self.cal_processor.span_max = float(self.cfg_span_max_var.get())
            self.cent_processor.step_threshold = float(self.cfg_step_threshold_var.get())
            self.cent_processor.discard_frames = int(self.cfg_discard_var.get())
            self.cent_processor.steady_points_max = int(self.cfg_steady_var.get())

            import configparser
            cfg = configparser.ConfigParser()
            if os.path.exists(self.config_path):
                cfg.read(self.config_path, encoding="utf-8")
            if not cfg.has_section("Hardware"):
                cfg.add_section("Hardware")
            cfg.set("Hardware", "sensor_full_scale_g", str(p_range))
            cfg.set("Hardware", "centrifuge_test_g", str(t_limit))
            cfg.set("Hardware", "scale_factor", str(round(scale, 4)))

            if not cfg.has_section("Calibration"):
                cfg.add_section("Calibration")
            cfg.set("Calibration", "span_min", str(self.cal_processor.span_min))
            cfg.set("Calibration", "span_max", str(self.cal_processor.span_max))
            cfg.set("Calibration", "step_threshold_lsb", str(self.cent_processor.step_threshold))
            cfg.set("Calibration", "discard_frames", str(self.cent_processor.discard_frames))
            cfg.set("Calibration", "steady_points_max", str(self.cent_processor.steady_points_max))
            exp_str = ",".join(str(x) for x in self.cent_processor.expected_step_counts) if self.cent_processor.expected_step_counts else "0"
            cfg.set("Calibration", "expected_step_counts", exp_str)

            with open(self.config_path, "w", encoding="utf-8") as f:
                cfg.write(f)

            messagebox.showinfo("配置成功", "参数已成功生效并持久化保存至 settings.ini！")
            self.log(f"[参数更新] 物理量程={p_range}g, 测试上限={t_limit}g, 折算比={scale:.3f}x, 合理台阶门禁={exp_str}")
        except ValueError as e:
            messagebox.showerror("参数错误", f"输入的参数不合法: {str(e)}")

    def _on_lot_changed(self, *args):
        """实时缓存当前日期的 LOT 批次号，防止重启程序后重置回 1"""
        if getattr(self, "_suppress_lot_cache_save", False):
            return
        try:
            lot_raw = self.lot_var.get().strip()
            digits = "".join(filter(str.isdigit, lot_raw))
            if digits and int(digits) >= 1:
                self.consolidator.save_cached_lot(int(digits), date_str=self.date_var.get().strip())
        except Exception:
            pass

    def _on_date_changed(self, *args):
        """切换日期时自动加载对应日期的缓存 LOT 批次号并刷新良率看板"""
        try:
            d_str = self.date_var.get().strip()
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d_str):
                return
            restored_lot = self.consolidator.load_cached_lot(date_str=d_str)
            self._suppress_lot_cache_save = True
            try:
                self.lot_var.set(str(restored_lot))
            finally:
                self._suppress_lot_cache_save = False
            if hasattr(self, "stat_today_pass_var"):
                self.refresh_top_yield()
        except Exception:
            pass

    def _on_window_close(self):
        try:
            self._on_lot_changed()
            if self.is_capturing_var.get():
                if not messagebox.askyesno("退出确认", "当前正在进行 CAN 硬件实时采集，确定要退出并终止采集吗？"):
                    return
                self.log("[退出清理] 正在安全停止 CAN 实时采集...")
                self.can_collector.stop_capture()
            self.can_collector.cleanup()
        except Exception:
            pass
        finally:
            self.root.destroy()

    # =========================================================================
    # ZLG CAN 硬件实时采集控制核心 (需求 7: 严禁未连接 CAN 盒直接点击数据采集)
    # =========================================================================
    def _toggle_capture_buttons(self, state: str = "normal", active_btn=None):
        # 需求 3: 按键不得有灰色点击不了的情况，始终保持 normal，支持重复测试与异步操作
        for btn in getattr(self, "capture_buttons", []):
            if btn is None:
                continue
            try:
                btn.config(state="normal")
            except Exception:
                pass

    def _browse_file(self, path_var: tk.StringVar, title: str) -> Optional[str]:
        cur_path = path_var.get().strip()
        initialdir = None
        initialfile = None
        if cur_path:
            if os.path.exists(cur_path):
                initialdir = os.path.dirname(os.path.abspath(cur_path))
                initialfile = os.path.basename(cur_path)
            else:
                parent = os.path.dirname(os.path.abspath(cur_path))
                if os.path.exists(parent):
                    initialdir = parent
        if not initialdir:
            initialdir = self.data_root if os.path.exists(self.data_root) else None

        path = filedialog.askopenfilename(
            title=title,
            initialdir=initialdir,
            initialfile=initialfile,
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")]
        )
        return path

    def _stop_live_capture(self):
        if not self.is_capturing_var.get():
            return
        self.log("[CAN采集控制] 收到作业员人工停止指令，正在通知硬件平稳落盘保存...")
        self.status_var.set("正在停止采集并校验落盘文件...")
        self.can_collector.stop_capture()

    def _start_live_capture(self, target_key: str):
        # 需求 7 核心互锁：未连接 CAN 盒禁止启动采集
        if not self.can_connected_var.get():
            messagebox.showwarning(
                "CAN 盒未就绪",
                "当前未连接 CAN 盒设备！\n\n请先点击顶部的【打开CAN盒】连接硬件设备，再执行实时采集。"
            )
            return

        if self.is_capturing_var.get():
            if self.active_capture_key == target_key:
                self._stop_live_capture()
                return
            else:
                messagebox.showwarning("采集进行中", "当前已有 CAN 硬件采集任务正在运行，请先停止当前任务！")
                return

        btn_map = {
            "c1_axis1": getattr(self, "btn_cap_c1_a1", None),
            "c1_axis2": getattr(self, "btn_cap_c1_a2", None),
            "c1_rework": getattr(self, "btn_cap_c1_rw", None),
            "c2_axis1": getattr(self, "btn_cap_c2_a1", None),
            "c2_axis2": getattr(self, "btn_cap_c2_a2", None),
            "c2_rework": getattr(self, "btn_cap_c2_rw", None),
        }
        btn_key_map = {
            "c1_axis1": "c1_step1_btn",
            "c1_axis2": "c1_step3_btn",
            "c1_rework": "c1_rw_step2_btn",
            "c2_axis1": "c2_step1_btn",
            "c2_axis2": "c2_step2_btn",
            "c2_rework": "c2_rw_step2_btn",
        }
        current_btn = btn_map.get(target_key)

        ind_map = {
            "c1_axis1": getattr(self, "step_c1_cap1_ind", None),
            "c1_axis2": getattr(self, "step_c1_cap2_ind", None),
            "c1_rework": getattr(self, "step_c1_rw_2_ind", None),
            "c2_axis1": getattr(self, "step_c2_cap1_ind", None),
            "c2_axis2": getattr(self, "step_c2_cap2_ind", None),
            "c2_rework": getattr(self, "step_c2_rw_2_ind", None),
        }
        current_ind = ind_map.get(target_key)

        is_avail, avail_msg = self.can_collector.is_available()
        if not is_avail:
            messagebox.showerror(
                "ZLG 驱动未就绪",
                f"无法启动 CAN 硬件采集:\n{avail_msg}\n\n请确认驱动目录 zlgcan_file。"
            )
            return

        lot_raw = self.lot_var.get().strip() or "1"
        lot = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        key_meta = {
            "c1_axis1": ("Centrifuge1", "Axis1", self.c1_axis1_path_var, "Centrifuge 1 [Axis1]"),
            "c1_axis2": ("Centrifuge1", "Axis2", self.c1_axis2_path_var, "Centrifuge 1 [Axis2]"),
            "c1_rework": ("Centrifuge1", "Rework", self.c1_rework_can_path_var, "Centrifuge 1 [补测]"),
            "c2_axis1": ("Centrifuge2", "Axis1", self.c2_axis1_path_var, "Centrifuge 2 [Axis1]"),
            "c2_axis2": ("Centrifuge2", "Axis2", self.c2_axis2_path_var, "Centrifuge 2 [Axis2]"),
            "c2_rework": ("Centrifuge2", "Rework", self.c2_rework_can_path_var, "Centrifuge 2 [补测]"),
        }
        cent_name, axis_name, target_var, display_name = key_meta.get(
            target_key, ("Centrifuge1", "Data", self.c1_axis1_path_var, "CAN 数据")
        )

        # 取消 Live_Capture 文件夹，直接存入 Normal_Lot/lot{n} 或 Rework_Lot/lot{n}
        dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot, centrifuge_id=cent_name)
        if "rework" in target_key.lower():
            target_dir = dirs["rework_lot_dir"]
        else:
            target_dir = dirs["normal_lot_dir"]
        os.makedirs(target_dir, exist_ok=True)

        ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        target_filename = f"CrashSensor_{cent_name}_Raw_{axis_name}_{ts_str}.csv"
        live_csv_path = os.path.abspath(os.path.join(target_dir, target_filename))

        # 修改16 261201-第5项: 采集启动时立即将实时写入目标 CSV 路径绑定到对应轴向，
        # 支持【开始采集 -> 器件上电 -> 直接点击 ID Check -> 启动离心机旋转 -> 停止采集】一体化流程，无需中途停止！
        target_var.set(live_csv_path)
        if target_key == "c1_axis1":
            self.c1_mode_a["axis1_file"] = live_csv_path
        elif target_key == "c1_axis2":
            self.c1_mode_a["axis2_file"] = live_csv_path
        elif target_key == "c1_rework":
            self.c1_mode_b["rework_can_file"] = live_csv_path
        elif target_key == "c2_axis1":
            self.c2_mode_a["axis1_file"] = live_csv_path
        elif target_key == "c2_axis2":
            self.c2_mode_a["axis2_file"] = live_csv_path
        elif target_key == "c2_rework":
            self.c2_mode_b["rework_can_file"] = live_csv_path

        self.is_capturing_var.set(True)
        self.active_capture_key = target_key
        self.active_capture_btn = current_btn
        self.active_capture_csv_path = live_csv_path

        if current_btn:
            current_btn.config(text=self._t("btn_stop_capture"), style="StopCapture.TButton")
        if current_ind:
            current_ind.set_state("running", self._t("step_running"))
        self._toggle_capture_buttons(state="normal")

        self.status_var.set(f"正在实时采集写入 [{os.path.basename(live_csv_path)}] — 器件上电后可直接点击【ID Check】，确认后旋转并停止采集")
        self.progress_var.set(10.0)

        def _worker():
            try:
                self.log(f"\n>>> [CAN 实时采集启动] 目标: {display_name}, 批次: {lot}...")

                def _on_step(cur_step, total_step):
                    self.dispatch_to_main(
                        lambda: self.status_var.set(f"CAN 实时采集中 ({cur_step}s) - 点击【停止采集】结束")
                    )

                saved_path = self.can_collector.capture(
                    duration_sec=0,
                    target_dir=target_dir,
                    target_filename=target_filename,
                    log_callback=self.log,
                    progress_callback=_on_step,
                )

                def _on_success():
                    target_var.set(saved_path)
                    if target_key == "c1_axis1":
                        self.c1_mode_a["axis1_file"] = saved_path
                    elif target_key == "c1_axis2":
                        self.c1_mode_a["axis2_file"] = saved_path
                    elif target_key == "c1_rework":
                        self.c1_mode_b["rework_can_file"] = saved_path
                    elif target_key == "c2_axis1":
                        self.c2_mode_a["axis1_file"] = saved_path
                    elif target_key == "c2_axis2":
                        self.c2_mode_a["axis2_file"] = saved_path
                    elif target_key == "c2_rework":
                        self.c2_mode_b["rework_can_file"] = saved_path

                    self.status_var.set(f"CAN 采集完成: {os.path.basename(saved_path)}")
                    self.progress_var.set(100.0)
                    self.is_capturing_var.set(False)
                    self.active_capture_key = None
                    btn_text = self._t(btn_key_map.get(target_key, "btn_capture"))
                    if current_btn:
                        current_btn.config(text=btn_text, style="Pipeline.TButton")
                    if current_ind:
                        current_ind.set_state("success", self._t("step_success"))
                    self._toggle_capture_buttons(state="normal")
                    self.log(f"[CAN采集就绪] 原始数据已成功归档落盘: {os.path.abspath(saved_path)}")
                    messagebox.showinfo("CAN 采集成功", f"【{display_name}】实时数据采集完毕！\n\n已保存在:\n{os.path.abspath(saved_path)}")

                self.dispatch_to_main(_on_success)

            except Exception as ex:
                def _on_error(err=str(ex)):
                    self.status_var.set("CAN 采集异常中断")
                    self.progress_var.set(0.0)
                    self.is_capturing_var.set(False)
                    self.active_capture_key = None
                    btn_text = self._t(btn_key_map.get(target_key, "btn_capture"))
                    if current_btn:
                        current_btn.config(text=btn_text, style="Pipeline.TButton")
                    if current_ind:
                        current_ind.set_state("error", self._t("step_failed"))
                    self._toggle_capture_buttons(state="normal")
                    self.log(f"[CAN采集异常] {err}")
                    messagebox.showerror("CAN 采集失败", f"实时采集过程中发生异常:\n{err}")

                self.dispatch_to_main(_on_error)

        threading.Thread(target=_worker, daemon=True).start()

    # =========================================================================
    # Centrifuge 1 业务链路与指示灯状态联动
    # =========================================================================
    def _increment_lot(self):
        """需求 10: 收尾时自动生成下一个批次号 LOT + 1"""
        try:
            cur_lot_str = self.lot_var.get().strip()
            digits = "".join(filter(str.isdigit, cur_lot_str))
            if digits:
                next_lot = int(digits) + 1
                self.lot_var.set(str(next_lot))
                self.log(f"[批次更新] 批次收尾，批次号LOT自动递增为: {next_lot}")
        except Exception as lot_err:
            self.log(f"[批次递增异常] {str(lot_err)}")

    def _c1_clear_paths(self):
        # 需求 10: 重置/清空作为批次收尾，LOT + 1
        self._increment_lot()
        self.c1_axis1_path_var.set("")
        self.c1_axis2_path_var.set("")
        self.c1_proc2_axis1_path_var.set("")
        self.c1_proc2_axis2_path_var.set("")
        self.c1_mode_a["axis1_file"] = None
        self.c1_mode_a["axis2_file"] = None
        self.c1_mode_a["axis1_results"] = None
        self.c1_mode_a["axis2_results"] = None
        self.c1_mode_a["axis1_parsed_file"] = None
        self.c1_mode_a["axis2_parsed_file"] = None
        self.c1_mode_a["proc2_axis1_file"] = None
        self.c1_mode_a["proc2_axis2_file"] = None

        for ind in [getattr(self, "step_c1_cap1_ind", None),
                    getattr(self, "step_c1_id1_ind", None),
                    getattr(self, "step_c1_run1_ind", None),
                    getattr(self, "step_c1_cap2_ind", None),
                    getattr(self, "step_c1_id2_ind", None),
                    getattr(self, "step_c1_run2_ind", None),
                    getattr(self, "step_c1_cal_ind", None)]:
            if ind:
                ind.set_state("pending", self._t("step_pending"))

        if hasattr(self, "c1_channel_matrix"):
            self.c1_channel_matrix.reset_all()
        self.refresh_top_yield()

        self.log("[Centrifuge 1] 已清空全部轴向数据路径及状态，批次收尾完成，LOT自动+1。")

    def _c1_select_axis1(self):
        path = self._browse_file(self.c1_axis1_path_var, "选择 Centrifuge1 Axis1 CAN 数据 CSV")
        if path:
            self.c1_mode_a["axis1_file"] = path
            self.c1_axis1_path_var.set(path)
            self.step_c1_cap1_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 1] 载入 Axis1 原始数据: {os.path.abspath(path)}")

    def _c1_select_axis2(self):
        path = self._browse_file(self.c1_axis2_path_var, "选择 Centrifuge1 Axis2 CAN 数据 CSV")
        if path:
            self.c1_mode_a["axis2_file"] = path
            self.c1_axis2_path_var.set(path)
            self.step_c1_cap2_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 1] 载入 Axis2 原始数据: {os.path.abspath(path)}")

    def _c1_select_proc2_axis1(self):
        path = self._browse_file(self.c1_proc2_axis1_path_var, "选择 CrashSensor_Centrifuge1_ProcessedData2_Axis1 CSV")
        if path:
            self.c1_mode_a["proc2_axis1_file"] = path
            self.c1_proc2_axis1_path_var.set(path)
            self.log(f"[Centrifuge 1] 载入 ProcessedData2_Axis1: {os.path.abspath(path)}")

    def _c1_select_proc2_axis2(self):
        path = self._browse_file(self.c1_proc2_axis2_path_var, "选择 CrashSensor_Centrifuge1_ProcessedData2_Axis2 CSV")
        if path:
            self.c1_mode_a["proc2_axis2_file"] = path
            self.c1_proc2_axis2_path_var.set(path)
            self.log(f"[Centrifuge 1] 载入 ProcessedData2_Axis2: {os.path.abspath(path)}")

    # =========================================================================
    # 修改16-第2项: 独立 ID Check 按钮处理 (只检查器件 ID，不对台阶进行检查，ID 有器件则正常)
    # =========================================================================
    def _run_id_check(self, centrifuge_id: str, axis: str):
        if centrifuge_id == "Centrifuge1":
            path_var = self.c1_axis1_path_var if axis == "Axis1" else self.c1_axis2_path_var
            mode_dict = self.c1_mode_a
            file_key = "axis1_file" if axis == "Axis1" else "axis2_file"
            cap_ind = self.step_c1_cap1_ind if axis == "Axis1" else self.step_c1_cap2_ind
            id_ind = self.step_c1_id1_ind if axis == "Axis1" else self.step_c1_id2_ind
            matrix = getattr(self, "c1_channel_matrix", None)
        else:
            path_var = self.c2_axis1_path_var if axis == "Axis1" else self.c2_axis2_path_var
            mode_dict = self.c2_mode_a
            file_key = "axis1_file" if axis == "Axis1" else "axis2_file"
            cap_ind = self.step_c2_cap1_ind if axis == "Axis1" else self.step_c2_cap2_ind
            id_ind = self.step_c2_id1_ind if axis == "Axis1" else self.step_c2_id2_ind
            matrix = getattr(self, "c2_channel_matrix", None)

        expected_key = f"{'c1' if centrifuge_id == 'Centrifuge1' else 'c2'}_{axis.lower()}"
        is_live_same_axis = bool(self.is_capturing_var.get() and self.active_capture_key == expected_key)
        file_path = path_var.get().strip() or mode_dict.get(file_key)

        # 修改16 261201-第5项: 若当前正在实时采集该轴向，直接读取实时落盘的 CSV，无需停止采集！
        # 同时兼容新版实时目标 CSV 与旧版 zcanpro_canfd200u.py 写入 pz_test_data/CAN_Record_*.csv 的场景
        if is_live_same_axis:
            wait_t0 = time.time()
            live_file = None
            while (time.time() - wait_t0) < 2.0:
                if file_path and os.path.exists(file_path):
                    live_file = file_path
                    break
                cand_live = self.can_collector.get_active_live_csv()
                if cand_live and os.path.exists(cand_live):
                    live_file = cand_live
                    break
                time.sleep(0.05)
            if not live_file:
                messagebox.showwarning(
                    "实时文件尚未生成",
                    f"实时采集文件尚未落盘，请确认 CAN 盒已启动、已同步最新 zlgcan_file/zcanpro_canfd200u.py 并给器件上电后重试：\n"
                    f"目标路径: {file_path}\n"
                    f"默认缓存目录: {self.can_collector.data_folder}"
                )
                return
            file_path = live_file
        elif not file_path or not os.path.exists(file_path):
            picked = self._browse_file(path_var, f"选择 {centrifuge_id} {axis} CAN 数据 CSV (执行 ID Check)")
            if not picked or not os.path.exists(picked):
                return
            file_path = picked
            path_var.set(file_path)
            if cap_ind:
                cap_ind.set_state("success", self._t("step_success"))
        mode_dict[file_key] = file_path

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        if id_ind:
            id_ind.set_state("running", self._t("step_running"))
        self.status_var.set(f"{centrifuge_id} {axis} ID Check 检查中...")

        def task():
            self.log(f">>> [{centrifuge_id} {axis} ID Check] 仅检查器件 ID，不对加速度台阶进行检查...")
            try:
                parsed = self.can_parser.parse_can_raw_csv(file_path)
                slots = parsed.get("slots", {})
                dirs = self.consolidator.organize_directories(
                    date_str=date_str, lot_id=lot_id, centrifuge_id=centrifuge_id
                )
                ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                id_csv = self.consolidator.export_axis_idcheck_only(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts_str,
                    axis=axis,
                    parsed_slots=slots,
                    centrifuge_id=centrifuge_id,
                )

                valid_cnt = 0
                empty_cnt = 0
                err_cnt = 0
                for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                    s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                    sdata = slots.get(s_idx, {})
                    if sdata.get("is_valid"):
                        valid_cnt += 1
                    elif not sdata or sdata.get("status_msg") == "空载通道 (无器件)":
                        empty_cnt += 1
                    else:
                        err_cnt += 1

                self.log(
                    f"[{centrifuge_id} {axis} ID Check 完成] 有效器件(正常): {valid_cnt} 颗 | "
                    f"空载: {empty_cnt} 通道 | ID异常: {err_cnt} 通道 (未检查台阶)"
                )
                self.log(f" -> [IdCheck 报表]: {os.path.abspath(id_csv)}")
                self.dispatch_to_main(
                    self._on_id_check_done, centrifuge_id, axis, slots, id_ind, matrix, valid_cnt, empty_cnt, err_cnt, id_csv
                )
            except Exception as e:
                self.log(f"[错误] {centrifuge_id} {axis} ID Check 失败: {str(e)}")
                if id_ind:
                    self.dispatch_to_main(id_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "ID Check 错误", f"{centrifuge_id} {axis} ID Check 异常: {str(e)}")
                self.dispatch_to_main(self.status_var.set, f"{centrifuge_id} {axis} ID Check 失败")

        threading.Thread(target=task, daemon=True).start()

    def _on_id_check_done(
        self,
        centrifuge_id: str,
        axis: str,
        parsed_slots: Dict[int, Any],
        id_ind,
        matrix,
        valid_cnt: int,
        empty_cnt: int,
        err_cnt: int,
        id_csv: str,
    ):
        if id_ind:
            id_ind.set_state("success" if err_cnt == 0 else "error", self._t("step_success") if err_cnt == 0 else self._t("step_failed"))
        self.status_var.set(f"{centrifuge_id} {axis} ID Check 完成 (有效器件 {valid_cnt} 颗)")

        if matrix is not None:
            matrix.reset_all()
            matrix.set_data_name(f"{axis} ID Check")
            for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                sdata = (parsed_slots or {}).get(s_idx, {})
                dev_c = sdata.get("device_code_11", "")
                if sdata.get("is_valid"):
                    matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val="正常")
                elif not sdata or sdata.get("status_msg") == "空载通道 (无器件)":
                    matrix.set_channel_status(b_id, s_id, "missing", dev_code="", val="空载")
                else:
                    matrix.set_channel_status(b_id, s_id, "fail", dev_code=dev_c, val="ID异常")

        live_hint = (
            "\n\n[实时采集中] 采集仍在持续实时写入，无需重新采集！\n"
            "确认器件 ID 正常后，请直接启动离心机旋转，旋转完毕点击【停止采集】即可。"
            if self.is_capturing_var.get()
            else ""
        )
        messagebox.showinfo(
            "ID Check 完成",
            f"【{centrifuge_id} {axis} ID Check 检查完成】\n"
            f"(仅检查器件 ID，不对加速度台阶进行检查；ID 有器件即判定正常)\n\n"
            f"• 检测到有效器件 (正常): {valid_cnt} 颗\n"
            f"• 空载通道 (无器件): {empty_cnt} 通道\n"
            f"• ID 通信异常: {err_cnt} 通道\n\n"
            f"IdCheck 文件已导出:\n{os.path.abspath(id_csv)}{live_hint}"
        )

    def _c1_run_axis1(self):
        file_path = self.c1_axis1_path_var.get().strip() or self.c1_mode_a.get("axis1_file")
        if not file_path or not os.path.exists(file_path):
            picked = self._browse_file(self.c1_axis1_path_var, "选择 Centrifuge1 Axis1 CAN 数据 CSV")
            if not picked or not os.path.exists(picked):
                return
            file_path = picked
            self.c1_axis1_path_var.set(file_path)
            self.step_c1_cap1_ind.set_state("success", self._t("step_success"))
        self.c1_mode_a["axis1_file"] = file_path

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        self.step_c1_run1_ind.set_state("running", self._t("step_running"))
        self.status_var.set("Centrifuge1 Axis1 解析中...")
        self.progress_var.set(20)

        def task():
            self.log(">>> [Centrifuge 1] 开始执行 Axis1 测试数据解析...")
            try:
                parsed = self.can_parser.parse_can_raw_csv(file_path)
                self.c1_mode_a["axis1_results"] = parsed
                self.c1_mode_a["axis1_parsed_file"] = file_path
                valid_count = sum(1 for s in parsed["slots"].values() if s.get("is_valid"))
                self.log(f"[Axis1 完成] 成功提取 24 槽位数据，有效芯片: {valid_count} 颗")

                # 生成 ProcessedData1_Axis1、IdCheck_Axis1 及过程文件 (ProcessedData2_Axis1 + 波形台阶图)
                dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge1")
                ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                series_map = self.can_parser.extract_dynamic_acceleration_series(file_path)
                exported_files = self.consolidator.export_axis_processed_data1_and_idcheck(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts_str,
                    axis="Axis1",
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    paired_neg_series_map=None,
                    centrifuge_id="Centrifuge1"
                )
                proc_artifacts = self.consolidator.export_axis_process_artifacts(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts_str,
                    axis="Axis1",
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    cent_processor=self.cent_processor,
                    centrifuge_id="Centrifuge1",
                    generate_plots=True,
                    step_only_pass=False,
                    peak_abs_range=(80.0, 130.0),
                )
                # 离心机测试1单轴数据解析独立判定: 台阶数正常 + 峰值平台均值_LSB 在 [80, 130] 范围内为 Pass，否则报错 Fail
                analysis_map = proc_artifacts.get("analysis_map", {})
                axis_matrix_slots = {}
                pass_cnt = 0
                fail_cnt = 0
                empty_cnt = 0
                for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                    s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                    sdata = parsed["slots"].get(s_idx, {})
                    ser = series_map.get(s_idx, []) or []
                    a_info = analysis_map.get(s_idx, {})
                    pres = a_info.get("plateau_res", {})
                    nz = pres.get("nonzero_plateaus", [])
                    peak_m = a_info.get("peak_mean")
                    mean_0 = pres.get("mean_0")
                    has_step = (len(nz) >= 1) and (peak_m is not None)
                    single_pass = bool(a_info.get("single_axis_pass", False))
                    fail_reason = a_info.get("single_axis_fail_reason", "")
                    if s_idx in parsed["slots"] and peak_m is not None:
                        parsed["slots"][s_idx]["mean_acceleration"] = peak_m

                    formula_disp = self._format_step_minus_zero(peak_m, mean_0)
                    dev_c = (sdata.get("device_code_11") or "") if sdata.get("is_valid") else (f"CH_B{b_id}S{s_id}" if ser else "")
                    if not sdata.get("is_valid") and not ser:
                        empty_cnt += 1
                        axis_matrix_slots[s_idx] = {"state": "missing", "dev_code": "", "val": "空载"}
                    elif single_pass:
                        pass_cnt += 1
                        axis_matrix_slots[s_idx] = {"state": "pass", "dev_code": dev_c, "val": formula_disp if formula_disp is not None else peak_m, "num_steps": len(nz)}
                    else:
                        fail_cnt += 1
                        short_tag = "无台阶" if not has_step else (formula_disp if formula_disp is not None else ("超限" if "峰值平台均值超限" in str(fail_reason) else "异常"))
                        axis_matrix_slots[s_idx] = {"state": "fail", "dev_code": dev_c, "val": short_tag, "num_steps": len(nz)}
                        self.log(f" [!] Axis1 单轴解析 Fail (Slot {s_idx}, {dev_c or f'B{b_id}S{s_id}'}): {fail_reason or '未检测到有效加速度台阶'}")

                self.c1_mode_a["proc2_axis1_file"] = proc_artifacts["proc2"]
                self.dispatch_to_main(self.c1_proc2_axis1_path_var.set, proc_artifacts["proc2"])

                self.log(
                    f"[Axis1 单轴解析判定 (台阶门禁 + |峰值|∈[80,130])] Pass: {pass_cnt} 颗 | "
                    f"Fail: {fail_cnt} 颗 | 空载: {empty_cnt} 通道"
                )
                self.log(f" -> [规范输出] ProcessedData1: {os.path.abspath(exported_files['proc1'])}")
                self.log(f" -> [规范输出] IdCheck: {os.path.abspath(exported_files['id_check'])}")
                self.log(f" -> [过程文件] ProcessedData2 (可手动编辑后供步骤⑤合流): {os.path.abspath(proc_artifacts['proc2'])}")
                self.log(f" -> [过程图谱] 已生成 {len(proc_artifacts['plot_files'])} 张单轴台阶波形图: {os.path.abspath(proc_artifacts['plot_dir'])}")

                self.dispatch_to_main(self._c1_on_axis1_done, axis_matrix_slots, pass_cnt, fail_cnt, empty_cnt)
            except Exception as e:
                self.log(f"[错误] Axis1 解析失败: {str(e)}")
                self.dispatch_to_main(self.step_c1_run1_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "错误", f"Axis1 处理异常: {str(e)}")
                self.dispatch_to_main(self.status_var.set, "Axis1 解析失败")

        threading.Thread(target=task, daemon=True).start()

    def _c1_on_axis1_done(self, axis_matrix_slots=None, pass_cnt: int = 0, fail_cnt: int = 0, empty_cnt: int = 0):
        # 单轴数据解析按钮独立 Pass 判定 (有台阶即 Pass，不与双轴合流标定混淆)
        if pass_cnt > 0 and fail_cnt == 0:
            self.step_c1_run1_ind.set_state("success", self._t("step_success"))
        elif pass_cnt > 0:
            self.step_c1_run1_ind.set_state("error", "部分无台阶")
        else:
            self.step_c1_run1_ind.set_state("error", "无台阶")

        self.progress_var.set(40)
        self.status_var.set(f"Axis1 解析完成 (有台阶Pass: {pass_cnt} | 无台阶Fail: {fail_cnt})，等待工装翻转")
        self.btn_c1_run_a2.config(state="normal")

        # 22 通道矩阵展示单轴解析独立判定结果 (绿色=有台阶Pass, 黄色=空载, 红色=无台阶Fail)
        if axis_matrix_slots is not None and hasattr(self, "c1_channel_matrix"):
            self.c1_channel_matrix.reset_all()
            self.c1_channel_matrix.set_data_name("Axis1 数据解析(有台阶Pass)")
            for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                info = axis_matrix_slots.get(s_idx)
                if not info:
                    self.c1_channel_matrix.set_channel_status(b_id, s_id, "missing", dev_code="", val="空载")
                else:
                    self.c1_channel_matrix.set_channel_status(
                        b_id, s_id, info.get("state", "missing"),
                        dev_code=info.get("dev_code", ""),
                        val=info.get("val", ""),
                    )

        messagebox.showinfo(
            "Axis1 数据解析完成 (工装换装确认)",
            f"【Centrifuge 1 Axis1 单轴数据解析完成】\n"
            f"(单轴解析独立判定标准：检出有效加速度台阶即 Pass，不进行双轴标定门禁拦截)\n\n"
            f"• 有台阶 Pass: {pass_cnt} 颗\n"
            f"• 无台阶 Fail: {fail_cnt} 颗\n"
            f"• 空载通道: {empty_cnt} 通道\n\n"
            f"请产线作业员执行以下工装操作：\n"
            f"1. 翻转工装治具至 Axis2 方向；\n"
            f"2. 确认治具锁紧螺丝固定牢固；\n"
            f"3. 确认完毕后点击【确定】继续进行 Axis2 测试！"
        )
        self.log("[换装确认] 作业员已确认工装翻转并锁紧，就绪 Axis2 工况。")

    def _c1_run_axis2(self):
        file_path = self.c1_axis2_path_var.get().strip() or self.c1_mode_a.get("axis2_file")
        if not file_path or not os.path.exists(file_path):
            picked = self._browse_file(self.c1_axis2_path_var, "选择 Centrifuge1 Axis2 CAN 数据 CSV")
            if not picked or not os.path.exists(picked):
                return
            file_path = picked
            self.c1_axis2_path_var.set(file_path)
            self.step_c1_cap2_ind.set_state("success", self._t("step_success"))
        self.c1_mode_a["axis2_file"] = file_path

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        self.step_c1_run2_ind.set_state("running", self._t("step_running"))
        self.status_var.set("Centrifuge1 Axis2 解析中...")
        self.progress_var.set(60)

        def task():
            self.log(">>> [Centrifuge 1] 开始执行 Axis2 测试数据解析...")
            try:
                parsed = self.can_parser.parse_can_raw_csv(file_path)
                self.c1_mode_a["axis2_results"] = parsed
                self.c1_mode_a["axis2_parsed_file"] = file_path
                valid_count = sum(1 for s in parsed["slots"].values() if s.get("is_valid"))
                self.log(f"[Axis2 完成] 成功提取 24 槽位数据，有效芯片: {valid_count} 颗")

                # 生成 ProcessedData1_Axis2、IdCheck_Axis2 及过程文件 (ProcessedData2_Axis2 + 波形台阶图)
                dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge1")
                ts_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                series_map = self.can_parser.extract_dynamic_acceleration_series(file_path)
                exported_files = self.consolidator.export_axis_processed_data1_and_idcheck(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts_str,
                    axis="Axis2",
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    paired_neg_series_map=None,
                    centrifuge_id="Centrifuge1"
                )
                proc_artifacts = self.consolidator.export_axis_process_artifacts(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts_str,
                    axis="Axis2",
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    cent_processor=self.cent_processor,
                    centrifuge_id="Centrifuge1",
                    generate_plots=True,
                    step_only_pass=False,
                    peak_abs_range=(80.0, 130.0),
                )
                # 离心机测试1单轴数据解析独立判定: 台阶数正常 + 峰值平台均值_LSB 在 [80, 130] 范围内为 Pass，否则报错 Fail
                analysis_map = proc_artifacts.get("analysis_map", {})
                axis_matrix_slots = {}
                pass_cnt = 0
                fail_cnt = 0
                empty_cnt = 0
                for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                    s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                    sdata = parsed["slots"].get(s_idx, {})
                    ser = series_map.get(s_idx, []) or []
                    a_info = analysis_map.get(s_idx, {})
                    pres = a_info.get("plateau_res", {})
                    nz = pres.get("nonzero_plateaus", [])
                    peak_m = a_info.get("peak_mean")
                    mean_0 = pres.get("mean_0")
                    has_step = (len(nz) >= 1) and (peak_m is not None)
                    single_pass = bool(a_info.get("single_axis_pass", False))
                    fail_reason = a_info.get("single_axis_fail_reason", "")
                    if s_idx in parsed["slots"] and peak_m is not None:
                        parsed["slots"][s_idx]["mean_acceleration"] = peak_m

                    formula_disp = self._format_step_minus_zero(peak_m, mean_0)
                    dev_c = (sdata.get("device_code_11") or "") if sdata.get("is_valid") else (f"CH_B{b_id}S{s_id}" if ser else "")
                    if not sdata.get("is_valid") and not ser:
                        empty_cnt += 1
                        axis_matrix_slots[s_idx] = {"state": "missing", "dev_code": "", "val": "空载"}
                    elif single_pass:
                        pass_cnt += 1
                        axis_matrix_slots[s_idx] = {"state": "pass", "dev_code": dev_c, "val": formula_disp if formula_disp is not None else peak_m, "num_steps": len(nz)}
                    else:
                        fail_cnt += 1
                        short_tag = "无台阶" if not has_step else (formula_disp if formula_disp is not None else ("超限" if "峰值平台均值超限" in str(fail_reason) else "异常"))
                        axis_matrix_slots[s_idx] = {"state": "fail", "dev_code": dev_c, "val": short_tag, "num_steps": len(nz)}
                        self.log(f" [!] Axis2 单轴解析 Fail (Slot {s_idx}, {dev_c or f'B{b_id}S{s_id}'}): {fail_reason or '未检测到有效加速度台阶'}")

                self.c1_mode_a["proc2_axis2_file"] = proc_artifacts["proc2"]
                self.dispatch_to_main(self.c1_proc2_axis2_path_var.set, proc_artifacts["proc2"])

                self.log(
                    f"[Axis2 单轴解析判定 (台阶门禁 + |峰值|∈[80,130])] Pass: {pass_cnt} 颗 | "
                    f"Fail: {fail_cnt} 颗 | 空载: {empty_cnt} 通道"
                )
                self.log(f" -> [规范输出] ProcessedData1: {os.path.abspath(exported_files['proc1'])}")
                self.log(f" -> [规范输出] IdCheck: {os.path.abspath(exported_files['id_check'])}")
                self.log(f" -> [过程文件] ProcessedData2 (可手动编辑后供步骤⑤合流): {os.path.abspath(proc_artifacts['proc2'])}")
                self.log(f" -> [过程图谱] 已生成 {len(proc_artifacts['plot_files'])} 张单轴台阶波形图: {os.path.abspath(proc_artifacts['plot_dir'])}")

                self.dispatch_to_main(self._c1_on_axis2_done, axis_matrix_slots, pass_cnt, fail_cnt, empty_cnt)
            except Exception as e:
                self.log(f"[错误] Axis2 解析失败: {str(e)}")
                self.dispatch_to_main(self.step_c1_run2_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "错误", f"Axis2 处理异常: {str(e)}")
                self.dispatch_to_main(self.status_var.set, "Axis2 解析失败")

        threading.Thread(target=task, daemon=True).start()

    def _c1_on_axis2_done(self, axis_matrix_slots=None, pass_cnt: int = 0, fail_cnt: int = 0, empty_cnt: int = 0):
        # 单轴数据解析按钮独立 Pass 判定 (有台阶即 Pass，不与双轴合流标定混淆)
        if pass_cnt > 0 and fail_cnt == 0:
            self.step_c1_run2_ind.set_state("success", self._t("step_success"))
        elif pass_cnt > 0:
            self.step_c1_run2_ind.set_state("error", "部分无台阶")
        else:
            self.step_c1_run2_ind.set_state("error", "无台阶")

        self.progress_var.set(80)
        self.status_var.set(f"Axis2 解析完成 (有台阶Pass: {pass_cnt} | 无台阶Fail: {fail_cnt})，就绪进行双轴合流标定")
        self.btn_c1_run_cal.config(state="normal")

        # 22 通道矩阵展示单轴解析独立判定结果 (绿色=有台阶Pass, 黄色=空载, 红色=无台阶Fail)
        if axis_matrix_slots is not None and hasattr(self, "c1_channel_matrix"):
            self.c1_channel_matrix.reset_all()
            self.c1_channel_matrix.set_data_name("Axis2 数据解析(有台阶Pass)")
            for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                info = axis_matrix_slots.get(s_idx)
                if not info:
                    self.c1_channel_matrix.set_channel_status(b_id, s_id, "missing", dev_code="", val="空载")
                else:
                    self.c1_channel_matrix.set_channel_status(
                        b_id, s_id, info.get("state", "missing"),
                        dev_code=info.get("dev_code", ""),
                        val=info.get("val", ""),
                    )

        messagebox.showinfo(
            "Axis2 数据解析完成",
            f"【Centrifuge 1 Axis2 单轴数据解析完成】\n"
            f"(单轴解析独立判定标准：检出有效加速度台阶即 Pass，不进行双轴标定门禁拦截)\n\n"
            f"• 有台阶 Pass: {pass_cnt} 颗\n"
            f"• 无台阶 Fail: {fail_cnt} 颗\n"
            f"• 空载通道: {empty_cnt} 通道\n\n"
            f"请执行【⑤ 双轴合流标定】进行最终双轴极性、Span 门禁判定与标定输出。"
        )

    def _c1_run_consolidation(self):
        """
        修复问题14:
        Centrifuge1 双轴合流标定严格基于 CrashSensor_Centrifuge1_ProcessedData2_Axis1 与
        CrashSensor_Centrifuge1_ProcessedData2_Axis2 的【峰值平台均值_LSB】和【状态】列计算：
        - 不再对原始 CAN 波形二次重判 Pass/Fail，避免“通信或链路异常 - 中段异常骤降”反复刷屏；
        - 支持操作员在 Excel 中手动修正均值并将状态改为 Pass/Passed，检测到 Pass 即可直接计算并输出标定文件。
        """
        p2_a1 = self.c1_proc2_axis1_path_var.get().strip() or self.c1_mode_a.get("proc2_axis1_file")
        p2_a2 = self.c1_proc2_axis2_path_var.get().strip() or self.c1_mode_a.get("proc2_axis2_file")

        if not p2_a1 or not os.path.exists(p2_a1):
            picked1 = self._browse_file(
                self.c1_proc2_axis1_path_var,
                "选择 CrashSensor_Centrifuge1_ProcessedData2_Axis1 CSV"
            )
            if not picked1 or not os.path.exists(picked1):
                return
            p2_a1 = picked1
            self.c1_proc2_axis1_path_var.set(p2_a1)

        if not p2_a2 or not os.path.exists(p2_a2):
            picked2 = self._browse_file(
                self.c1_proc2_axis2_path_var,
                "选择 CrashSensor_Centrifuge1_ProcessedData2_Axis2 CSV"
            )
            if not picked2 or not os.path.exists(picked2):
                return
            p2_a2 = picked2
            self.c1_proc2_axis2_path_var.set(p2_a2)

        self.c1_mode_a["proc2_axis1_file"] = p2_a1
        self.c1_mode_a["proc2_axis2_file"] = p2_a2

        bad_files = []
        if not self.consolidator.is_processed_data2_csv(p2_a1):
            bad_files.append(f"Axis1: {os.path.basename(p2_a1)}")
        if not self.consolidator.is_processed_data2_csv(p2_a2):
            bad_files.append(f"Axis2: {os.path.basename(p2_a2)}")
        if bad_files:
            messagebox.showwarning(
                "文件格式不符",
                "步骤⑤双轴合流标定需要选择 ProcessedData2_Axis1 与 ProcessedData2_Axis2 CSV 文件\n"
                "(需包含“峰值平台均值_LSB”和“状态”列)！\n\n"
                f"当前未能识别的文件:\n - " + "\n - ".join(bad_files) + "\n\n"
                "请先执行步骤②/④生成 ProcessedData2，或在 P2_A1 / P2_A2 处浏览选择对应 CSV。"
            )
            return

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        self.step_c1_cal_ind.set_state("running", self._t("step_running"))
        self.status_var.set(f"批次 {lot_id} 双轴标定合流计算中...")

        def task():
            self.log(f">>> 开始执行批次 {lot_id} 双轴数据合流标定 [直接读取 ProcessedData2_Axis1 / Axis2 峰值平台均值_LSB]...")
            try:
                dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge1")
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

                self.log(f" -> 读取 ProcessedData2_Axis1: {os.path.abspath(p2_a1)}")
                self.log(f" -> 读取 ProcessedData2_Axis2: {os.path.abspath(p2_a2)}")
                tested_list, p2_summary_rows = self.consolidator.pair_processed_data2_files(
                    proc2_axis1_csv=p2_a1,
                    proc2_axis2_csv=p2_a2,
                    lot_id=lot_id,
                )
                if not tested_list:
                    raise ValueError("未能从所选的 ProcessedData2_Axis1/Axis2 文件中解析到任何有效器件记录！")

                for t_item in tested_list:
                    ax1_m = t_item.get("Axis1_Mean")
                    ax2_m = t_item.get("Axis2_Mean")
                    if t_item["is_valid"] and ax1_m is not None and ax2_m is not None:
                        self.log(
                            f"   [Pass合流 B{t_item['board_id']}S{t_item['sensor_id']} | {t_item['device_code_11']} ({t_item['fixture_type']})] "
                            f"Axis1={ax1_m:.2f}, Axis2={ax2_m:.2f} -> 进入标定计算"
                        )
                    elif t_item["is_valid"]:
                        self.log(
                            f"   [缺轴待复测 B{t_item['board_id']}S{t_item['sensor_id']} | {t_item['device_code_11']}] "
                            f"Axis1={f'{ax1_m:.2f}' if ax1_m is not None else '缺失'}, "
                            f"Axis2={f'{ax2_m:.2f}' if ax2_m is not None else '缺失'}"
                        )

                normal, rework, abnormal = self.consolidator.classify_devices(
                    tested_list, calibration_processor=self.cal_processor
                )

                # 仅提示双轴合流阶段新发现的极性/标定门禁问题，不重复刷单轴阶段已提示的 Fail 原因
                for abn in abnormal:
                    if abn.get("异常类型") != "单轴数据未Pass":
                        self.log(
                            f"   [标定门禁拦截] {abn.get('芯片编号_HEX')} (B{abn.get('供电板编号')}S{abn.get('通道编号')}): "
                            f"{abn.get('异常类型')} - {abn.get('原始错误信息')}"
                        )

                # 需求 13: 导出三清单 (自动清理同批次旧文件)
                out_files = self.consolidator.export_tri_lists(dirs["daily_dir"], ts, normal, rework, abnormal)
                cal_file = self.consolidator.export_calibration_file(dirs["calibration_dir"], ts, lot_id, normal, centrifuge_id="Centrifuge1")

                cal_lookup = {}
                for it in normal:
                    cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": it.get("Span", "-"), "ADJ_HEX": it.get("ADJ_HEX", "-"), "状态": "Passed"}
                for it in rework:
                    cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": "-", "ADJ_HEX": "-", "状态": f"Rework({it.get('缺失轴向', '')})"}
                for it in abnormal:
                    cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": it.get("Span", "-"), "ADJ_HEX": "-", "状态": f"Fail({it.get('异常类型', '')})"}

                dual_artifacts = None
                if p2_summary_rows:
                    for row in p2_summary_rows:
                        c_info = cal_lookup.get(str(row.get("芯片编号_HEX")), {})
                        row["Span"] = c_info.get("Span", "-")
                        row["ADJ_HEX"] = c_info.get("ADJ_HEX", "-")
                        if c_info.get("状态"):
                            row["状态"] = c_info["状态"]
                    p2_sum_path = os.path.join(
                        dirs["normal_lot_dir"],
                        f"CrashSensor_Centrifuge1_ProcessedData2_DualAxis_Summary_{ts}_{lot_id}.csv"
                    )
                    self.consolidator._write_csv(p2_sum_path, p2_summary_rows)
                    self.log(f"[双轴合流汇总表]: {os.path.abspath(p2_sum_path)}")

                # 为每颗标定通过的芯片单独生成 6 字节标定寄存器配置文件 (5b/5a/58/57/55/54)
                reg_artifacts = self.consolidator.export_per_chip_register_configs(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts,
                    lot_id=lot_id,
                    normal_list=normal,
                    calibration_processor=self.cal_processor,
                )
                self.last_cal_reg_dir = reg_artifacts["reg_dir"]

                mtp_updated = 0
                for item in normal:
                    dev_c = item.get("芯片编号_HEX")
                    adj_hex = item.get("ADJ_HEX")
                    if dev_c and adj_hex and dev_c not in ("00000000000", "000000000000"):
                        template_file = os.path.join(self.data_root, "MTP_DATA", "before-calibration", f"{dev_c}.txt")
                        out_mtp_file = os.path.join(self.data_root, "MTP_DATA", "after-calibration", f"{dev_c}-after-calibration.txt")
                        if os.path.exists(template_file):
                            try:
                                with open(template_file, "r", encoding="utf-8", newline="") as f_in:
                                    content = f_in.read()
                                # 合流标定阶段仅写入 6 字节标定寄存器 (5B/5A/58/57/55/54)，不污染其它寄存器；
                                # 剩余附加寄存器 (二次 3D=D1 / 三次 3D=F1 及 64..69) 统一在“批量修改寄存器TXT”功能中修改
                                reg_updates = {
                                    addr: item.get(f"Reg_{addr}")
                                    for addr in ("5b", "5a", "58", "57", "55", "54")
                                    if item.get(f"Reg_{addr}") and item.get(f"Reg_{addr}") != "-"
                                }
                                patched_txt, patch_cnt, _ = self.cal_processor.patch_register_txt_content(content, reg_updates)
                                if patch_cnt > 0:
                                    new_content = patched_txt
                                else:
                                    new_content, _ = self.cal_processor.update_mtp_content(content, adj_hex)
                                os.makedirs(os.path.dirname(out_mtp_file), exist_ok=True)
                                with open(out_mtp_file, "w", encoding="utf-8", newline="") as f_out:
                                    f_out.write(new_content)
                                mtp_updated += 1
                            except Exception as mtp_err:
                                self.log(f"[MTP 写入失败] {dev_c}: {str(mtp_err)}")

                self.log(f"[三清单产出完成 (归档至 {dirs['day']}日目录)]:\n - Normal: {os.path.abspath(out_files['normal'])}\n - Rework: {os.path.abspath(out_files['rework'])}\n - Abnormal: {os.path.abspath(out_files['abnormal'])}")
                self.log(f"[标定汇总归档]: {os.path.abspath(cal_file)}")
                self.log(f"[单芯片标定寄存器配置 ({len(reg_artifacts['chip_files'])} 颗)]:\n - 独立TXT目录: {os.path.abspath(reg_artifacts['reg_dir'])}\n - 寄存器汇总CSV: {os.path.abspath(reg_artifacts['summary_csv'])}")
                if dual_artifacts:
                    self.log(f"[双轴合流过程文件]:\n - 合并原始码值CSV: {os.path.abspath(dual_artifacts['merged_raw_csv'])}\n - 合并稳态阶梯CSV: {os.path.abspath(dual_artifacts['merged_staircase_csv'])}\n - 双轴台阶汇总CSV: {os.path.abspath(dual_artifacts['dual_axis_summary_csv'])}\n - 过程图谱目录 ({len(dual_artifacts['plot_files'])}张): {os.path.abspath(dual_artifacts['merged_plot_dir'])}")
                self.log(f"[MTP 修调更新]: 成功写入 {mtp_updated} 颗标定文件")

                # 提取 Axis2 工装实际在位器件位置映射，确保双轴合流右图 100% 按 Axis2 位置图摆放，
                # 严禁仅在 Axis1 出现(不在 Axis2 工装上)的器件覆盖 Axis2 同工位器件！
                axis2_chips_pos = {
                    str(t_item.get("device_code_11", "")): (
                        int(t_item.get("board_id", 0)),
                        int(t_item.get("sensor_id", 0)),
                    )
                    for t_item in tested_list
                    if t_item.get("has_axis2")
                }
                self.dispatch_to_main(self._c1_on_consolidation_done, normal, rework, abnormal, axis2_chips_pos)
            except Exception as e:
                self.log(f"[错误] 标定整合失败: {str(e)}")
                self.dispatch_to_main(self.step_c1_cal_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "整合错误", str(e))
                self.dispatch_to_main(self.status_var.set, "合流计算失败")

        threading.Thread(target=task, daemon=True).start()

    def _c1_on_consolidation_done(self, normal, rework, abnormal, axis2_chips_pos: Optional[Dict[str, Any]] = None):
        n_c = len(normal)
        r_c = len(rework)
        a_c = len(abnormal)
        total = n_c + r_c + a_c
        yield_rate = (n_c / total * 100) if total > 0 else 0.0

        # 双轴合流标定按钮独立 Pass 判定 (基于双轴配对 + 极性门禁 + Span 标定门禁)
        if n_c == 0 and (a_c > 0 or r_c > 0):
            self.step_c1_cal_ind.set_state("error", self._t("step_failed"))
        else:
            self.step_c1_cal_ind.set_state("success", self._t("step_success"))
        self.progress_var.set(100)
        self.status_var.set(f"双轴合流标定完成 (Pass: {n_c} | Rework: {r_c} | Fail: {a_c})")

        summary_txt = (
            f"首测状态: 完成 | 合格 (Normal): {n_c} | "
            f"待复测 (Rework): {r_c} | 异常: {a_c} | 良率: {yield_rate:.1f}%"
        )
        self.c1_summary_var.set(summary_txt)

        # 需求 6: 22 通道矩阵 (双轴合流标定) 严格按 Axis2 物理位置图摆放，
        # 仅绘制 Axis2 工装实际在位器件，严禁仅 Axis1 存在的器件覆盖 Axis2 工位！
        if hasattr(self, "c1_channel_matrix"):
            self.c1_channel_matrix.reset_all()
            self.c1_channel_matrix.set_data_name("双轴合流标定(按Axis2位置)")

            def _resolve_ax2_pos(item: Dict[str, Any]):
                dev_code = str(item.get("芯片编号_HEX", ""))
                if axis2_chips_pos is not None:
                    return axis2_chips_pos.get(dev_code)
                return (
                    int(item.get("供电板编号", item.get("board_id", 0))),
                    int(item.get("通道编号", item.get("sensor_id", 0))),
                )

            for item in normal:
                pos = _resolve_ax2_pos(item)
                if not pos:
                    continue
                b_id, s_id = pos
                dev_c = item.get("芯片编号_HEX", "")
                span_v = item.get("Span")
                self.c1_channel_matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val=span_v)
            for item in rework:
                pos = _resolve_ax2_pos(item)
                if not pos:
                    continue
                b_id, s_id = pos
                dev_c = item.get("芯片编号_HEX", "")
                self.c1_channel_matrix.set_channel_status(b_id, s_id, "rework", dev_code=dev_c, val="复测")
            for item in abnormal:
                pos = _resolve_ax2_pos(item)
                if not pos:
                    continue
                b_id, s_id = pos
                dev_c = item.get("芯片编号_HEX", "")
                self.c1_channel_matrix.set_channel_status(b_id, s_id, "fail", dev_code=dev_c, val="Fail")

        # 需求 4 & 修改18-第2项: 同步写入按芯片编号唯一索引的全局 Pass/Fail 总表 (Chip_Yield_Master.csv)
        # 避免首测 Fail 复测 Pass 重复计数；同时保留当日批次日志兼容
        date_str = self.date_var.get().strip()
        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge1")
        chip_yield_updates = []
        for it in (normal or []):
            chip_yield_updates.append({
                "chip_code": it.get("芯片编号_HEX", ""),
                "status": "Pass",
                "reason": "-",
            })
        for it in (rework or []):
            chip_yield_updates.append({
                "chip_code": it.get("芯片编号_HEX", ""),
                "status": "Fail",
                "reason": it.get("失败原因", "缺轴待复测"),
            })
        for it in (abnormal or []):
            chip_yield_updates.append({
                "chip_code": it.get("芯片编号_HEX", ""),
                "status": "Fail",
                "reason": it.get("异常类型", it.get("原始错误信息", "异常")),
            })
        if chip_yield_updates:
            self.consolidator.upsert_chip_yield_records(
                chip_yield_updates,
                date_str=date_str,
                lot_id=lot_id,
                centrifuge_id="Centrifuge1",
            )
        if (n_c + a_c) > 0:
            self.consolidator.record_batch_yield(dirs["daily_dir"], lot_id=lot_id, batch_pass=n_c, batch_fail=a_c, date_str=date_str)
        self.refresh_top_yield()

        messagebox.showinfo(
            "批次处理完成",
            f"【Centrifuge 1 首测双轴测试与标定全部完成】\n\n"
            f"• 合格通过 (Normal): {n_c} 颗\n"
            f"• 待复测 (Rework): {r_c} 颗\n"
            f"• 异常报废 (Abnormal): {a_c} 颗\n"
            f"• 批次首测直通良率: {yield_rate:.1f}%\n\n"
            f"已生成三大清单与 MTP 标定修调文件至当日归档目录。"
        )

    # --- Centrifuge 1 补测方法 ---
    def _c1_clear_rework_paths(self):
        self.c1_rework_list_path_var.set("")
        self.c1_rework_can_path_var.set("")
        self.c1_mode_b["rework_list_file"] = None
        self.c1_mode_b["rework_can_file"] = None
        self.step_c1_rw_1_ind.set_state("pending", self._t("step_pending"))
        self.step_c1_rw_2_ind.set_state("pending", self._t("step_pending"))
        self.step_c1_rw_3_ind.set_state("pending", self._t("step_pending"))
        if hasattr(self, "c1_rw_channel_matrix"):
            self.c1_rw_channel_matrix.reset_all()
        self.refresh_top_yield()

    def _c1_select_rework_list(self):
        path = self._browse_file(self.c1_rework_list_path_var, "选择待复测清单 Rework_List CSV")
        if path:
            self.c1_mode_b["rework_list_file"] = path
            self.c1_rework_list_path_var.set(path)
            try:
                df = pd.read_csv(path, dtype=str)
                count = len(df)
                slots = []
                codes = []
                for _, r in df.iterrows():
                    b = r.get("供电板编号")
                    s = r.get("通道编号")
                    c = r.get("芯片编号_HEX")
                    if b and s:
                        slots.append(f"板{b}-通{s}")
                    if c:
                        codes.append(str(c))
                self.c1_mode_b["whitelist_slots"] = slots
                self.c1_mode_b["whitelist_devices"] = codes
                self.step_c1_rw_1_ind.set_state("success", self._t("step_success"))
                self.log(f"[白名单锁定] 成功载入 {count} 个待复测通道白名单: {os.path.abspath(path)}")
            except Exception as e:
                self.step_c1_rw_1_ind.set_state("error", self._t("step_failed"))
                messagebox.showerror("读取错误", f"无法解析清单: {str(e)}")

    def _c1_select_rework_can(self):
        path = self._browse_file(self.c1_rework_can_path_var, "选择补测 CAN 数据 CSV")
        if path:
            self.c1_mode_b["rework_can_file"] = path
            self.c1_rework_can_path_var.set(path)
            self.step_c1_rw_2_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 1] 载入补测 CAN 数据: {os.path.abspath(path)}")

    def _c1_run_rework(self):
        rework_list_file = self.c1_rework_list_path_var.get().strip() or self.c1_mode_b.get("rework_list_file")
        rework_can_file = self.c1_rework_can_path_var.get().strip() or self.c1_mode_b.get("rework_can_file")

        if not rework_list_file or not os.path.exists(rework_list_file):
            picked = self._browse_file(self.c1_rework_list_path_var, "选择待复测清单 Rework_List CSV")
            if not picked or not os.path.exists(picked):
                return
            rework_list_file = picked
            self.c1_rework_list_path_var.set(rework_list_file)
            self.c1_mode_b["rework_list_file"] = rework_list_file

        if not rework_can_file or not os.path.exists(rework_can_file):
            picked = self._browse_file(self.c1_rework_can_path_var, "选择补测 CAN 数据 CSV")
            if not picked or not os.path.exists(picked):
                return
            rework_can_file = picked
            self.c1_rework_can_path_var.set(rework_can_file)
            self.c1_mode_b["rework_can_file"] = rework_can_file

        # 读取待复测清单芯片白名单及缺失轴向 (修改18-第2项: 无需手动选正负向，按芯片编号自动匹配并核对更新总表)
        rework_axis_by_code: Dict[str, str] = {}
        try:
            df_wl = self.consolidator._read_processed_data2_dataframe(rework_list_file)
            wl_codes = []
            if df_wl is not None and not df_wl.empty and "芯片编号_HEX" in df_wl.columns:
                for _, r in df_wl.iterrows():
                    c_norm = self.consolidator.normalize_device_code_12(r.get("芯片编号_HEX", ""))
                    if c_norm and set(c_norm) != {"0"}:
                        wl_codes.append(c_norm)
                        miss_ax = str(r.get("缺失轴向", "")).strip()
                        if miss_ax in ("Axis1", "Axis2"):
                            rework_axis_by_code[c_norm] = miss_ax
            self.c1_mode_b["whitelist_devices"] = list(dict.fromkeys(wl_codes))
        except Exception as e:
            self.step_c1_rw_3_ind.set_state("error", self._t("step_failed"))
            messagebox.showerror("读取错误", f"无法解析待复测清单: {str(e)}")
            return

        date_str = self.date_var.get().strip()
        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw

        self.step_c1_rw_3_ind.set_state("running", self._t("step_running"))
        self.status_var.set("模式 B 补测缝合中 (自动识别极性)...")
        self.progress_var.set(30)

        def task():
            self.log(">>> 开始执行模式 B 定向补测 (自动识别极性并按芯片编号核对更新 Pass/Fail 总表)...")
            try:
                parsed = self.can_parser.parse_can_raw_csv(rework_can_file)
                series_rw = self.can_parser.extract_dynamic_acceleration_series(rework_can_file)
                fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
                analysis_rw = self.cent_processor.analyze_slot_plateaus(series_rw, "Auto", fixture_map)

                whitelist_set = set(self.c1_mode_b.get("whitelist_devices") or [])
                resolved_codes = []
                resolved_details = []
                chip_yield_updates = []

                for s_idx, item in parsed["slots"].items():
                    raw_code = item.get("芯片器件码") or item.get("device_code_11") or ""
                    code = self.consolidator.normalize_device_code_12(raw_code)
                    if not code or set(code) == {"0"}:
                        continue
                    if whitelist_set and code not in whitelist_set:
                        continue

                    b_id, s_id = CentrifugeCANParser.get_slot_from_global_index(s_idx)
                    fixture = "N" if (b_id in (1, 2)) else "P"
                    a_info = analysis_rw.get(s_idx, {})
                    m_rw = a_info.get("peak_mean")
                    pres = a_info.get("plateau_res", {})
                    mean_0 = float(pres.get("mean_0") or 0.0)
                    if m_rw is None or a_info.get("is_fault"):
                        reason = "; ".join(a_info.get("fault_reasons", [])) or "补测未检测到有效台阶"
                        self.log(f"[复测未通过] 芯片 {code}: {reason}")
                        chip_yield_updates.append({"chip_code": code, "status": "Fail", "reason": f"复测失败: {reason}"})
                        continue

                    corr_val = float(m_rw)
                    # 自动判定本次实测属于 Axis1 还是 Axis2 (无需手动勾选正负向)
                    detected_axis = rework_axis_by_code.get(code)
                    if detected_axis not in ("Axis1", "Axis2"):
                        is_axis1_polarity = (fixture == "P" and corr_val >= 0) or (fixture == "N" and corr_val < 0)
                        detected_axis = "Axis1" if is_axis1_polarity else "Axis2"

                    if detected_axis == "Axis1":
                        ax1_v = corr_val
                        ax2_v = -corr_val
                    else:
                        ax2_v = corr_val
                        ax1_v = -corr_val

                    pos_v = ax1_v if fixture == "P" else ax2_v
                    neg_v = ax2_v if fixture == "P" else ax1_v

                    try:
                        reg_info = self.cal_processor.calculate_calibration_registers(
                            pos_v, neg_v, pos_zero_mean=mean_0, neg_zero_mean=mean_0
                        )
                        span = reg_info["span"]
                        adj_hex = reg_info.get("adj_max_hex", "-")
                    except Exception as e:
                        self.log(f"[警告] 芯片 {code} 补测后未通过 Span 门禁: {str(e)}")
                        chip_yield_updates.append({"chip_code": code, "status": "Fail", "reason": f"复测Span门禁: {str(e)}"})
                        continue

                    resolved_codes.append(code)
                    chip_yield_updates.append({"chip_code": code, "status": "Pass", "reason": "-"})
                    formula_rw = self._format_step_minus_zero(corr_val, mean_0)
                    resolved_details.append({
                        "工位": s_idx,
                        "供电板编号": b_id,
                        "通道编号": s_id,
                        "工装类别": fixture,
                        "芯片编号_HEX": code,
                        "完整32位Hex_UID": item.get("uid_32", "-"),
                        "Axis1_均值": f"{ax1_v:.2f}",
                        "Axis2_均值": f"{ax2_v:.2f}",
                        "实测扣零位公式": formula_rw or f"{corr_val:.2f}",
                        "Span": f"{span:.2f}",
                        "ADJ_HEX": adj_hex,
                        "状态": "Passed",
                        "完成时间": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    })

                normal_file = rework_list_file.replace("Rework_List", "Normal_List")
                self.consolidator.update_rework_to_normal_closure(
                    rework_csv_path=rework_list_file,
                    normal_csv_path=normal_file,
                    resolved_device_codes=resolved_codes,
                    resolved_details=resolved_details
                )
                # 修改18-第2项: 核对全局 Pass/Fail 总表，存在旧记录则覆盖更新为最新日期测试结果 (Fail->Pass 自动消减)
                if chip_yield_updates:
                    self.consolidator.upsert_chip_yield_records(
                        chip_yield_updates,
                        date_str=date_str,
                        lot_id=f"{lot_id}_Rework",
                        centrifuge_id="Centrifuge1",
                    )

                self.log(f"[补测与缝合完成] 成功闭环 {len(resolved_codes)} 颗器件，已同步核对更新 Pass/Fail 总表与 Normal_List")
                self.dispatch_to_main(self._c1_on_rework_done, len(resolved_codes), resolved_details)
            except Exception as e:
                self.log(f"[错误] 定向复测异常: {str(e)}")
                self.dispatch_to_main(self.step_c1_rw_3_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "复测错误", str(e))
                self.dispatch_to_main(self.status_var.set, "定向补测失败")

        threading.Thread(target=task, daemon=True).start()

    def _c1_on_rework_done(self, count: int, resolved_details=None):
        self.step_c1_rw_3_ind.set_state("success", self._t("step_success"))
        self.progress_var.set(100)
        self.status_var.set("补测缝合完成")

        # 需求 5 & 6: 更新 C1 补测通道矩阵
        if hasattr(self, "c1_rw_channel_matrix"):
            self.c1_rw_channel_matrix.set_data_name("补测缝合闭环")
            if resolved_details:
                for item in resolved_details:
                    b_id = int(item.get("供电板编号", 0))
                    s_id = int(item.get("通道编号", 0))
                    dev_c = item.get("芯片编号_HEX", "")
                    disp_v = item.get("实测扣零位公式") or item.get("Span")
                    self.c1_rw_channel_matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val=disp_v)

        self.refresh_top_yield()

        messagebox.showinfo(
            "复测缝合完成",
            f"【Centrifuge 1 补测数据缝合与良率闭环完成】\n\n"
            f"• 成功修复并通过: {count} 颗芯片\n"
            f"• Rework_List 对应记录已更新为 Resolved\n"
            f"• 修复记录已归档至当日 Normal_List"
        )

    # =========================================================================
    # Centrifuge 2 业务链路与指示灯状态联动 (修改16: 二次烧录开启SOC，仅测 160g 单台阶 + 一次测试数据处理)
    # =========================================================================
    @staticmethod
    def _format_step_minus_zero(peak_val: Optional[float], zero_val: Optional[float]) -> Optional[str]:
        """格式化 '台阶-零位=净值' 公式，直观展示扣零位后的真实数值 (如 -327.3-(-5.0)=-322.3)"""
        if peak_val is None:
            return None
        p = float(peak_val)
        z = float(zero_val) if zero_val is not None else 0.0
        net = p - z
        if z < 0:
            return f"{p:.1f}-({z:.1f})={net:.1f}"
        return f"{p:.1f}-{z:.1f}={net:.1f}"

    def _build_c2_processor(self, zero_p: float = 35.0, zero_n: float = -35.0) -> CentrifugeProcessor:
        """
        修改16-第1项: 构建二次烧录专用的 160g 单台阶处理器 (expected_step_counts=(1,))，
        与第一次离心机的 4/2 台阶配置完全隔离，避免开启 SOC 后只测 160g 时被误判为台阶数不足。
        """
        proc = CentrifugeProcessor(config_path=self.config_path)
        proc.expected_step_counts = (1,)
        proc.zero_division_p = float(zero_p)
        proc.zero_division_n = float(zero_n)
        proc.step_threshold = float(self.cent_processor.step_threshold)
        proc.discard_frames = int(self.cent_processor.discard_frames)
        proc.steady_points_max = int(self.cent_processor.steady_points_max)
        return proc

    def _c2_clear_paths(self):
        # 需求 10: 重置/清空作为批次收尾，LOT + 1
        self._increment_lot()
        self.c2_axis1_path_var.set("")
        self.c2_axis2_path_var.set("")
        self.c2_mode_a["axis1_file"] = None
        self.c2_mode_a["axis2_file"] = None
        self.c2_mode_a["axis1_results"] = None
        self.c2_mode_a["axis2_results"] = None
        self.c2_mode_a["integration_rows"] = None

        for ind in [getattr(self, "step_c2_cap1_ind", None),
                    getattr(self, "step_c2_id1_ind", None),
                    getattr(self, "step_c2_run1_ind", None),
                    getattr(self, "step_c2_cap2_ind", None),
                    getattr(self, "step_c2_id2_ind", None),
                    getattr(self, "step_c2_run2_ind", None),
                    getattr(self, "step_c2_proc_ind", None),
                    getattr(self, "step_c2_exp_ind", None)]:
            if ind:
                ind.set_state("pending", self._t("step_pending"))

        if hasattr(self, "c2_channel_matrix"):
            self.c2_channel_matrix.reset_all()
        self.refresh_top_yield()

        self.c2_summary_var.set("验证状态: 待机就绪")
        self.log("[Centrifuge 2] 已清空全部轴向数据路径及状态，批次收尾完成，LOT自动+1。")

    def _c2_run_single_axis(self, axis: str):
        """
        修改16-第1项: 二次烧录离心机一次测试数据处理 (仅 160g 单台阶):
        - 支持单独对 Axis1 或 Axis2 的单次离心机 160g 实测 CSV 执行完整数据处理
        - 提取 160g 单台阶稳态均值、0g 基线均值、单轴灵敏度 (LSB/g) 及极性/零偏判定
        - 输出 IdCheck、ProcessedData1、ProcessedData2、SingleTest_160g 汇总 CSV 与波形图，并实时刷新 22 通道矩阵
        - 同步缓存 integration_rows，支持单次测试后直接点击导出整合报表
        """
        path_var = self.c2_axis1_path_var if axis == "Axis1" else self.c2_axis2_path_var
        file_key = "axis1_file" if axis == "Axis1" else "axis2_file"
        res_key = "axis1_results" if axis == "Axis1" else "axis2_results"
        cap_ind = self.step_c2_cap1_ind if axis == "Axis1" else self.step_c2_cap2_ind
        run_ind = self.step_c2_run1_ind if axis == "Axis1" else self.step_c2_run2_ind

        file_path = path_var.get().strip() or self.c2_mode_a.get(file_key)
        if not file_path or not os.path.exists(file_path):
            picked = self._browse_file(path_var, f"选择 Centrifuge2 {axis} 160g 一次测试 CAN 数据 CSV")
            if not picked or not os.path.exists(picked):
                return
            file_path = picked
            path_var.set(file_path)
            if cap_ind:
                cap_ind.set_state("success", self._t("step_success"))
        self.c2_mode_a[file_key] = file_path

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        try:
            zero_p = float(self.c2_zero_p_var.get())
            zero_n = float(self.c2_zero_n_var.get())
            target_160g = float(self.c2_target_160g_var.get())
            tol_160g = abs(float(self.c2_tol_160g_var.get()))
        except Exception:
            zero_p, zero_n, target_160g, tol_160g = 35.0, -35.0, 320.0, 5.0

        if run_ind:
            run_ind.set_state("running", self._t("step_running"))
        self.status_var.set(f"Centrifuge2 {axis} 160g 一次测试数据处理中...")

        def task():
            self.log(f">>> [Centrifuge 2] 开始执行 {axis} 一次测试数据处理 (二次烧录仅 160g 单台阶模式)...")
            try:
                c2_proc = self._build_c2_processor(zero_p=zero_p, zero_n=zero_n)
                dirs = self.consolidator.organize_directories(
                    date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge2"
                )
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

                parsed = self.can_parser.parse_can_raw_csv(file_path)
                series_map = self.can_parser.extract_dynamic_acceleration_series(file_path)
                self.c2_mode_a[res_key] = parsed

                exported = self.consolidator.export_axis_processed_data1_and_idcheck(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts,
                    axis=axis,
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    centrifuge_id="Centrifuge2",
                )
                proc_artifacts = self.consolidator.export_axis_process_artifacts(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts,
                    axis=axis,
                    parsed_slots=parsed["slots"],
                    series_map=series_map,
                    cent_processor=c2_proc,
                    centrifuge_id="Centrifuge2",
                    generate_plots=True,
                    step_only_pass=True,
                )

                analysis_map = proc_artifacts.get("analysis_map", {})
                fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
                now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                single_rows = []
                integration_rows = []
                matrix_slots = {}

                for s in range(24):
                    b_id, s_id = CentrifugeCANParser.get_slot_from_global_index(s)
                    fixture = fixture_map[s]
                    sdata = parsed["slots"].get(s, {})
                    ser = series_map.get(s, []) or []
                    if not sdata.get("is_valid") and not ser:
                        continue

                    dev_code = (
                        (sdata.get("芯片器件码") or sdata.get("device_code_11"))
                        if sdata.get("is_valid")
                        else f"CH_B{b_id}S{s_id}"
                    )
                    a_info = analysis_map.get(s, {})
                    pres = a_info.get("plateau_res", {})
                    peak_m = a_info.get("peak_mean")
                    mean_0 = pres.get("mean_0")
                    nz = pres.get("nonzero_plateaus", [])
                    notes = list(a_info.get("fault_reasons", []))

                    # 修改19-第2/4项: 二次烧录 160g 阈值门禁:
                    # 1) 必须检测到有效 160g 台阶；
                    # 2) 扣除 0g 零位后的 160g 偏离幅值 |peak_m - mean_0| 需在 target_160g ± tol_160g (默认 320 ± 5 LSB) 内，超出即判 Fail！
                    has_step = (len(nz) >= 1) and (peak_m is not None)
                    fail_reasons: List[str] = []
                    if not has_step:
                        fail_reasons.append("未检测到有效加速度台阶")
                    net_160g = abs(peak_m - (mean_0 or 0.0)) if peak_m is not None else None
                    if peak_m is not None:
                        expect_pos = (fixture == "P" and axis == "Axis1") or (fixture == "N" and axis == "Axis2")
                        if expect_pos and peak_m <= 0:
                            fail_reasons.append(f"极性反转({fixture}/{axis}预期>0, 实测{peak_m:.2f})")
                        elif (not expect_pos) and peak_m >= 0:
                            fail_reasons.append(f"极性反转({fixture}/{axis}预期<0, 实测{peak_m:.2f})")
                    if mean_0 is not None and (mean_0 > zero_p or mean_0 < zero_n):
                        fail_reasons.append(f"零偏超限({mean_0:.2f}不在[{zero_n:g},{zero_p:g}])")
                    if net_160g is not None and abs(net_160g - target_160g) > tol_160g:
                        fail_reasons.append(
                            f"160g偏离零位超限({net_160g:.2f}不在{target_160g:g}±{tol_160g:g}LSB)"
                        )

                    is_pass = has_step and (len(fail_reasons) == 0)
                    sens_val = net_160g / 160.0 if net_160g is not None else None
                    all_diag = fail_reasons + [x for x in notes if x not in fail_reasons]
                    fault_diag = "; ".join(all_diag) if all_diag else "-"

                    row_common = {
                        "工位": s,
                        "LOT编号": lot_id,
                        "供电板编号": b_id,
                        "通道编号": s_id,
                        "CAN_ID": f"0x1{b_id}{s_id}",
                        "通道号": f"0x25{chr(64 + b_id)}",
                        "芯片编号_HEX": dev_code,
                        "工装类别": fixture,
                        "测试轴向": axis,
                        "测试加速度_g": 160,
                        "检测到台阶数": len(nz),
                        "0g零偏_LSB": f"{mean_0:.2f}" if mean_0 is not None else "-",
                        "160g峰值均值_LSB": f"{peak_m:.2f}" if peak_m is not None else "-",
                        "160g扣零位幅值_LSB": f"{net_160g:.2f}" if net_160g is not None else "-",
                        "目标阈值_LSB": f"{target_160g:g}±{tol_160g:g}",
                        "单轴灵敏度_LSB_per_g": f"{sens_val:.4f}" if sens_val is not None else "-",
                        "检验结论": "Passed" if is_pass else "Fail",
                        "异常原因": "; ".join(fail_reasons) if fail_reasons else "-",
                        "波形诊断备注": fault_diag,
                        "归档时间": now_str,
                    }
                    single_rows.append(row_common)
                    integration_rows.append(row_common)

                    matrix_display = self._format_step_minus_zero(peak_m, mean_0)
                    matrix_slots[s] = {
                        "is_valid": is_pass,
                        "device_code_11": dev_code,
                        "mean_acceleration": matrix_display if matrix_display is not None else peak_m,
                        "status_msg": "正常" if is_pass else ("超限" if has_step else "无台阶"),
                    }

                single_csv = os.path.join(
                    dirs["normal_lot_dir"],
                    f"CrashSensor_Centrifuge2_SingleTest_160g_{axis}_{ts}.csv"
                )
                self.consolidator._write_csv(single_csv, single_rows)
                self.c2_mode_a["integration_rows"] = integration_rows

                # 二次 Pass/Fail 独立按芯片编号去重计数 (存入 Centrifuge2/Data_Consolidation/Chip_Yield_Master.csv)
                c2_yield_updates = [
                    {
                        "chip_code": r["芯片编号_HEX"],
                        "status": "Pass" if r["检验结论"] == "Passed" else "Fail",
                        "reason": r.get("异常原因", "-"),
                    }
                    for r in single_rows
                    if r.get("芯片编号_HEX") and not str(r.get("芯片编号_HEX")).startswith("CH_")
                ]
                if c2_yield_updates:
                    self.consolidator.upsert_chip_yield_records(
                        c2_yield_updates,
                        date_str=date_str,
                        lot_id=f"{lot_id}_{axis}",
                        centrifuge_id="Centrifuge2",
                    )

                pass_cnt = sum(1 for r in single_rows if r["检验结论"] == "Passed")
                total_cnt = len(single_rows)
                pass_rate = (pass_cnt / total_cnt * 100.0) if total_cnt > 0 else 0.0

                self.log(f" -> [规范输出] IdCheck: {os.path.abspath(exported['id_check'])}")
                self.log(f" -> [规范输出] ProcessedData1: {os.path.abspath(exported['proc1'])}")
                self.log(f" -> [过程文件] ProcessedData2: {os.path.abspath(proc_artifacts['proc2'])}")
                self.log(f" -> [160g 一次测试汇总]: {os.path.abspath(single_csv)} (通过 {pass_cnt}/{total_cnt}, {pass_rate:.1f}%)")
                self.log(f" -> [过程图谱] 已生成 {len(proc_artifacts['plot_files'])} 张 160g 波形图: {os.path.abspath(proc_artifacts['plot_dir'])}")

                self.dispatch_to_main(
                    self._c2_on_single_axis_done,
                    axis,
                    run_ind,
                    matrix_slots,
                    pass_cnt,
                    total_cnt,
                    pass_rate,
                    single_csv,
                )
            except Exception as e:
                self.log(f"[错误] Centrifuge2 {axis} 一次测试数据处理失败: {str(e)}")
                if run_ind:
                    self.dispatch_to_main(run_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "处理异常", f"Centrifuge2 {axis} 160g 一次测试处理异常: {str(e)}")
                self.dispatch_to_main(self.status_var.set, f"Centrifuge2 {axis} 处理失败")

        threading.Thread(target=task, daemon=True).start()

    def _c2_on_single_axis_done(
        self,
        axis: str,
        run_ind,
        matrix_slots: Dict[int, Any],
        pass_cnt: int,
        total_cnt: int,
        pass_rate: float,
        single_csv: str,
    ):
        try:
            t_g = float(self.c2_target_160g_var.get())
            tol_g = abs(float(self.c2_tol_160g_var.get()))
        except Exception:
            t_g, tol_g = 320.0, 5.0

        if run_ind:
            fail_cnt = max(0, total_cnt - pass_cnt)
            if pass_cnt > 0 and fail_cnt == 0:
                run_ind.set_state("success", self._t("step_success"))
            elif pass_cnt > 0:
                run_ind.set_state("error", "部分超限/Fail")
            else:
                run_ind.set_state("error", "全部超限/Fail")
        self.c2_summary_var.set(f"验证状态: {axis} 160g 解析完成 (Pass {pass_cnt}/{total_cnt}, {pass_rate:.1f}%, 阈值 {t_g:g}±{tol_g:g}LSB)")
        self.status_var.set(f"Centrifuge2 {axis} 160g 解析完成 (Pass {pass_cnt}/{total_cnt})")

        if hasattr(self, "c2_channel_matrix"):
            self.c2_channel_matrix.reset_all()
            self.c2_channel_matrix.set_data_name(f"二次160g {axis} ({t_g:g}±{tol_g:g}LSB)")
            for b_id, s_id in CHANNEL_TO_BOARD_SENSOR.values():
                s_idx = CentrifugeCANParser.get_global_slot_index(b_id, s_id)
                sdata = matrix_slots.get(s_idx)
                if not sdata:
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "missing", dev_code="", val="空载")
                    continue
                dev_c = sdata.get("device_code_11", "")
                acc_v = sdata.get("mean_acceleration")
                if sdata.get("is_valid"):
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val=acc_v)
                else:
                    fail_display = acc_v if acc_v is not None else (sdata.get("status_msg") or "无台阶")
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "fail", dev_code=dev_c, val=fail_display)

        self.refresh_top_yield()
        messagebox.showinfo(
            "一次测试处理完成",
            f"【Centrifuge 2 {axis} 一次测试数据处理完成 (160g 单台阶)】\n\n"
            f"• 合格通过: {pass_cnt} / {total_cnt} ({pass_rate:.1f}%)\n"
            f"• 结果汇总表:\n{os.path.abspath(single_csv)}"
        )

    def _c2_select_axis1(self):
        path = self._browse_file(self.c2_axis1_path_var, "选择 Centrifuge2 Axis1 数据 CSV")
        if path:
            self.c2_mode_a["axis1_file"] = path
            self.c2_axis1_path_var.set(path)
            self.step_c2_cap1_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 2] 载入 Axis1 验证数据: {os.path.abspath(path)}")

    def _c2_select_axis2(self):
        path = self._browse_file(self.c2_axis2_path_var, "选择 Centrifuge2 Axis2 数据 CSV")
        if path:
            self.c2_mode_a["axis2_file"] = path
            self.c2_axis2_path_var.set(path)
            self.step_c2_cap2_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 2] 载入 Axis2 验证数据: {os.path.abspath(path)}")

    def _c2_run_processing(self):
        a1_path = self.c2_axis1_path_var.get().strip() or self.c2_mode_a.get("axis1_file")
        a2_path = self.c2_axis2_path_var.get().strip() or self.c2_mode_a.get("axis2_file")
        a1_file = a1_path if (a1_path and os.path.exists(a1_path)) else None
        a2_file = a2_path if (a2_path and os.path.exists(a2_path)) else None

        if not a1_file and not a2_file:
            picked1 = self._browse_file(self.c2_axis1_path_var, "选择 Centrifuge2 Axis1 数据 CSV")
            if picked1 and os.path.exists(picked1):
                a1_file = picked1
                self.c2_axis1_path_var.set(a1_file)
                self.step_c2_cap1_ind.set_state("success", self._t("step_success"))
            if not a1_file:
                return

        self.c2_mode_a["axis1_file"] = a1_file
        self.c2_mode_a["axis2_file"] = a2_file

        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        # 读取 Centrifuge 2 页面配置的零偏阈值、160g 目标阈值 (320±5 LSB) 与步进序列参数
        try:
            zero_p = float(self.c2_zero_p_var.get())
            zero_n = float(self.c2_zero_n_var.get())
            fixed_step = float(self.c2_fixed_step_var.get())
            target_160g = float(self.c2_target_160g_var.get())
            tol_160g = abs(float(self.c2_tol_160g_var.get()))
        except Exception:
            zero_p, zero_n, fixed_step, target_160g, tol_160g = 35.0, -35.0, 160.0, 320.0, 5.0

        step_mode = self.c2_step_mode_var.get()
        custom_seq = None
        if step_mode == "custom_sequence":
            raw_seq = self.c2_custom_seq_var.get().replace(",", " ").split()
            try:
                custom_seq = [float(x) for x in raw_seq if x.strip()]
            except ValueError:
                custom_seq = None

        self.step_c2_proc_ind.set_state("running", self._t("step_running"))
        self.status_var.set("Centrifuge2 双轴合流验证处理中...")
        self.progress_var.set(25)

        def task():
            self.log(">>> [Centrifuge 2] 开始执行双轴合流验证处理 (二次烧录仅 160g 单台阶模式)...")
            try:
                c2_proc = self._build_c2_processor(zero_p=zero_p, zero_n=zero_n)

                dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge2")
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}

                parsed1 = self.can_parser.parse_can_raw_csv(a1_file) if a1_file else {"slots": {}}
                series1 = self.can_parser.extract_dynamic_acceleration_series(a1_file) if a1_file else {s: [] for s in range(24)}
                parsed2 = self.can_parser.parse_can_raw_csv(a2_file) if a2_file else {"slots": {}}
                series2 = self.can_parser.extract_dynamic_acceleration_series(a2_file) if a2_file else {s: [] for s in range(24)}

                self.c2_mode_a["axis1_results"] = parsed1 if a1_file else None
                self.c2_mode_a["axis2_results"] = parsed2 if a2_file else None

                # 单轴过程文件 (IdCheck + ProcessedData1 + ProcessedData2 + 单轴波形图，严格按 160g 单台阶解析)
                for axis_name, file_path, parsed_x, series_x in [
                    ("Axis1", a1_file, parsed1, series1),
                    ("Axis2", a2_file, parsed2, series2),
                ]:
                    if not file_path:
                        continue
                    self.log(f" -> 解析 {axis_name}: {os.path.abspath(file_path)}")
                    self.consolidator.export_axis_processed_data1_and_idcheck(
                        lot_dir=dirs["normal_lot_dir"],
                        timestamp=ts,
                        axis=axis_name,
                        parsed_slots=parsed_x["slots"],
                        series_map=series_x,
                        centrifuge_id="Centrifuge2",
                    )
                    self.consolidator.export_axis_process_artifacts(
                        lot_dir=dirs["normal_lot_dir"],
                        timestamp=ts,
                        axis=axis_name,
                        parsed_slots=parsed_x["slots"],
                        series_map=series_x,
                        cent_processor=c2_proc,
                        centrifuge_id="Centrifuge2",
                        generate_plots=True,
                    )

                # 双轴智能合流配对
                paired_records = self.consolidator.pair_dual_axis_slots(
                    ax1_slots=parsed1["slots"],
                    ax2_slots=parsed2["slots"],
                    series1=series1,
                    series2=series2,
                    lot_id=lot_id,
                )
                analysis1 = c2_proc.analyze_slot_plateaus(series1, "Axis1", fixture_map) if a1_file else {}
                analysis2 = c2_proc.analyze_slot_plateaus(series2, "Axis2", fixture_map) if a2_file else {}

                for rec in paired_records:
                    s1 = rec["slot_index"]
                    s2 = rec["axis2_slot_index"]
                    rec["Axis1_Mean"] = analysis1.get(s1, {}).get("peak_mean") if rec["series_axis1"] else None
                    rec["Axis2_Mean"] = analysis2.get(s2, {}).get("peak_mean") if rec["series_axis2"] else None
                    rec["Axis1_Zero"] = analysis1.get(s1, {}).get("plateau_res", {}).get("mean_0") if rec["series_axis1"] else None
                    rec["Axis2_Zero"] = analysis2.get(s2, {}).get("plateau_res", {}).get("mean_0") if rec["series_axis2"] else None

                # 导出双轴合并原始码值 CSV、合并稳态阶梯 CSV、汇总表、过程图 PNG 及线性拟合图
                dual_artifacts = self.consolidator.export_dual_axis_process_artifacts(
                    lot_dir=dirs["normal_lot_dir"],
                    timestamp=ts,
                    lot_id=lot_id,
                    paired_records=paired_records,
                    cent_processor=c2_proc,
                    centrifuge_id="Centrifuge2",
                    custom_accel_seq=custom_seq if step_mode == "custom_sequence" else None,
                    fixed_step_g=fixed_step,
                    generate_plots=True,
                )

                # 生成真实指标的 ProcessedData3 与 Integration 缓存行
                proc3_rows = []
                integration_rows = []
                merged_map = dual_artifacts["channel_merged_map"]
                now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                matrix_slots = {}

                for rec in paired_records:
                    s = rec["slot_index"]
                    b_id = rec["board_id"]
                    s_id = rec["sensor_id"]
                    dev_code = rec["device_code_11"]
                    m_info = merged_map.get(s, {})
                    zb = m_info.get("zero_bias_lsb")
                    fit_r = m_info.get("fit_result")
                    steps = m_info.get("merged_step_means", [])
                    ax1_m = rec.get("Axis1_Mean")
                    ax2_m = rec.get("Axis2_Mean")
                    ax1_z = rec.get("Axis1_Zero")
                    ax2_z = rec.get("Axis2_Zero")

                    sens_str = f"{fit_r['slope_lsb_per_g']:.4f}" if fit_r else "-"
                    nl_str = f"{fit_r['max_nonlinearity_pct']:.3f}%" if fit_r else "-"
                    zb_str = f"{zb:.2f}" if zb is not None else "-"
                    steps_str = " | ".join([f"{v:.2f}" for v in steps]) if steps else "-"

                    # 修改19-第2/4项: 二次烧录 160g 偏离零位 320±5 LSB 阈值门禁 (Axis1 与 Axis2 分别核对)
                    net_ax1 = abs(ax1_m - (ax1_z if ax1_z is not None else (zb or 0.0))) if ax1_m is not None else None
                    net_ax2 = abs(ax2_m - (ax2_z if ax2_z is not None else (zb or 0.0))) if ax2_m is not None else None

                    extra_faults: List[str] = list(m_info.get("fault_reasons", [])) if m_info.get("is_fault") else []
                    is_pass = bool(rec["is_valid"]) and (not m_info.get("is_fault")) and (ax1_m is not None or ax2_m is not None) and len(steps) > 0
                    if zb is not None and (zb > zero_p or zb < zero_n):
                        is_pass = False
                        extra_faults.append(f"零偏超限({zb:.2f}不在[{zero_n:g},{zero_p:g}])")
                    if net_ax1 is not None and abs(net_ax1 - target_160g) > tol_160g:
                        is_pass = False
                        extra_faults.append(f"Axis1偏离零位超限({net_ax1:.2f}不在{target_160g:g}±{tol_160g:g}LSB)")
                    if net_ax2 is not None and abs(net_ax2 - target_160g) > tol_160g:
                        is_pass = False
                        extra_faults.append(f"Axis2偏离零位超限({net_ax2:.2f}不在{target_160g:g}±{tol_160g:g}LSB)")
                    fault_diag = "; ".join(extra_faults) if extra_faults else "-"

                    proc3_rows.append({
                        "工位": s,
                        "供电板编号": b_id,
                        "通道编号": s_id,
                        "芯片编号_HEX": dev_code,
                        "双轴合并台阶数": len(steps),
                        "合并台阶均值_LSB": steps_str,
                        "零偏_LSB": zb_str,
                        "拟合灵敏度_LSB_per_g": sens_str,
                        "非线性度_pct": nl_str,
                        "Axis1_峰值_LSB": f"{ax1_m:.2f}" if ax1_m is not None else "-",
                        "Axis2_峰值_LSB": f"{ax2_m:.2f}" if ax2_m is not None else "-",
                        "Axis1_扣零位幅值_LSB": f"{net_ax1:.2f}" if net_ax1 is not None else "-",
                        "Axis2_扣零位幅值_LSB": f"{net_ax2:.2f}" if net_ax2 is not None else "-",
                        "目标阈值_LSB": f"{target_160g:g}±{tol_160g:g}",
                        "状态": "Passed" if is_pass else "Fail",
                        "异常原因": fault_diag,
                    })
                    integration_rows.append({
                        "工位": s,
                        "LOT编号": lot_id,
                        "供电板编号": b_id,
                        "通道编号": s_id,
                        "CAN_ID": rec["can_id"],
                        "通道号": f"0x25{chr(64+b_id)}",
                        "芯片编号_HEX": dev_code,
                        "工装类别": rec["fixture_type"],
                        "双轴合并台阶数": len(steps),
                        "合并台阶均值_LSB": steps_str,
                        "零偏_LSB": zb_str,
                        "拟合灵敏度_LSB_per_g": sens_str,
                        "非线性度_pct": nl_str,
                        "Axis1_峰值_LSB": f"{ax1_m:.2f}" if ax1_m is not None else "-",
                        "Axis2_峰值_LSB": f"{ax2_m:.2f}" if ax2_m is not None else "-",
                        "Axis1_扣零位幅值_LSB": f"{net_ax1:.2f}" if net_ax1 is not None else "-",
                        "Axis2_扣零位幅值_LSB": f"{net_ax2:.2f}" if net_ax2 is not None else "-",
                        "目标阈值_LSB": f"{target_160g:g}±{tol_160g:g}",
                        "检验结论": "Passed" if is_pass else "Fail",
                        "异常原因": fault_diag,
                        "归档时间": now_str,
                    })
                    disp_peak = ax1_m if ax1_m is not None else ax2_m
                    disp_zero = ax1_z if ax1_m is not None else ax2_z
                    if disp_zero is None:
                        disp_zero = zb
                    disp_formula = self._format_step_minus_zero(disp_peak, disp_zero)
                    matrix_slots[s] = {
                        "is_valid": is_pass,
                        "device_code_11": dev_code,
                        "mean_acceleration": disp_formula if disp_formula is not None else disp_peak,
                        "status_msg": "正常" if is_pass else "异常",
                    }

                p3_file = os.path.join(
                    dirs["normal_lot_dir"],
                    f"CrashSensor_Centrifuge2_ProcessedData3_DualAxis_{ts}.csv"
                )
                self.consolidator._write_csv(p3_file, proc3_rows)
                self.c2_mode_a["integration_rows"] = integration_rows

                # 二次双轴验证结果独立写入 Centrifuge2 Pass/Fail 总表 (按芯片编号去重)
                c2_dual_yield_updates = [
                    {
                        "chip_code": r["芯片编号_HEX"],
                        "status": "Pass" if r["状态"] == "Passed" else "Fail",
                        "reason": r.get("异常原因", "-"),
                    }
                    for r in proc3_rows
                    if r.get("芯片编号_HEX") and not str(r.get("芯片编号_HEX")).startswith("CH_")
                ]
                if c2_dual_yield_updates:
                    self.consolidator.upsert_chip_yield_records(
                        c2_dual_yield_updates,
                        date_str=date_str,
                        lot_id=lot_id,
                        centrifuge_id="Centrifuge2",
                    )

                self.log(f" -> 已产出 Centrifuge2 双轴 ProcessedData3: {os.path.abspath(p3_file)}")
                self.log(f" -> [双轴合流过程文件]:\n - 合并原始码值CSV: {os.path.abspath(dual_artifacts['merged_raw_csv'])}\n - 合并稳态阶梯CSV: {os.path.abspath(dual_artifacts['merged_staircase_csv'])}\n - 过程图谱目录 ({len(dual_artifacts['plot_files'])}张): {os.path.abspath(dual_artifacts['merged_plot_dir'])}")

                pass_cnt = sum(1 for r in proc3_rows if r["状态"] == "Passed")
                total_cnt = len(proc3_rows)
                pass_rate = (pass_cnt / total_cnt * 100.0) if total_cnt > 0 else 0.0
                self.dispatch_to_main(self.progress_var.set, 80)
                self.dispatch_to_main(self.status_var.set, f"Centrifuge2 双轴合流处理完毕 (通过 {pass_cnt}/{total_cnt})")
                self.dispatch_to_main(self._c2_on_processing_done, dirs["normal_lot_dir"], matrix_slots, pass_rate)
            except Exception as e:
                self.log(f"[错误] Centrifuge2 处理异常: {str(e)}")
                self.dispatch_to_main(self.step_c2_proc_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "处理异常", str(e))
                self.dispatch_to_main(self.status_var.set, "Centrifuge2 处理异常")

        threading.Thread(target=task, daemon=True).start()

    def _c2_on_processing_done(self, out_dir: str, parsed_slots=None, pass_rate: float = 100.0):
        if parsed_slots and pass_rate <= 0.0:
            self.step_c2_proc_ind.set_state("error", self._t("step_failed"))
        else:
            self.step_c2_proc_ind.set_state("success", self._t("step_success"))
        self.c2_summary_var.set(f"验证状态: 双轴合流处理与过程文件生成成功！指标合格率: {pass_rate:.1f}%")

        # 需求 6: 22 通道矩阵 (第二次离心机) 重置后显示双轴合流验证结果
        if parsed_slots and hasattr(self, "c2_channel_matrix"):
            self.c2_channel_matrix.reset_all()
            self.c2_channel_matrix.set_data_name("第二次离心机双轴合流验证")
            for s, sdata in parsed_slots.items():
                b_id, s_id = CentrifugeCANParser.get_slot_from_global_index(s)
                dev_c = sdata.get("device_code_11", "")
                acc_v = sdata.get("peak_acceleration") if sdata.get("peak_acceleration") is not None else sdata.get("mean_acceleration")
                if sdata.get("is_valid"):
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val=acc_v)
                elif sdata.get("status_msg") == "空载通道 (无器件)":
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "missing", dev_code=dev_c, val="空载")
                else:
                    fail_disp = acc_v if acc_v is not None else "异常"
                    self.c2_channel_matrix.set_channel_status(b_id, s_id, "fail", dev_code=dev_c, val=fail_disp)

        self.refresh_top_yield()

        messagebox.showinfo("完成", f"Centrifuge 2 双轴合流校验处理完成！\n合并数据与过程图谱已导出至:\n{out_dir}")

    def _c2_export_integration(self):
        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw
        date_str = self.date_var.get().strip()

        integration_rows = self.c2_mode_a.get("integration_rows")
        if not integration_rows:
            # 支持跳过步骤 ③ 直接浏览/使用当前文件导出整合报表
            a1_path = self.c2_axis1_path_var.get().strip() or self.c2_mode_a.get("axis1_file")
            a2_path = self.c2_axis2_path_var.get().strip() or self.c2_mode_a.get("axis2_file")
            a1_file = a1_path if (a1_path and os.path.exists(a1_path)) else None
            a2_file = a2_path if (a2_path and os.path.exists(a2_path)) else None
            if not a1_file and not a2_file:
                picked = self._browse_file(self.c2_axis1_path_var, "选择 Centrifuge2 原始数据 CSV (直接导出整合报表)")
                if not picked or not os.path.exists(picked):
                    return
                a1_file = picked
                self.c2_axis1_path_var.set(a1_file)
            parsed1 = self.can_parser.parse_can_raw_csv(a1_file) if a1_file else {"slots": {}}
            series1 = self.can_parser.extract_dynamic_acceleration_series(a1_file) if a1_file else {s: [] for s in range(24)}
            parsed2 = self.can_parser.parse_can_raw_csv(a2_file) if a2_file else {"slots": {}}
            series2 = self.can_parser.extract_dynamic_acceleration_series(a2_file) if a2_file else {s: [] for s in range(24)}
            paired = self.consolidator.pair_dual_axis_slots(parsed1["slots"], parsed2["slots"], series1, series2, lot_id=lot_id)
            fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
            c2_proc = self._build_c2_processor(
                zero_p=float(self.c2_zero_p_var.get()),
                zero_n=float(self.c2_zero_n_var.get()),
            )
            an1 = c2_proc.analyze_slot_plateaus(series1, "Axis1", fixture_map) if a1_file else {}
            an2 = c2_proc.analyze_slot_plateaus(series2, "Axis2", fixture_map) if a2_file else {}
            try:
                fixed_step = float(self.c2_fixed_step_var.get())
            except Exception:
                fixed_step = 160.0
            custom_seq = None
            if self.c2_step_mode_var.get() == "custom_sequence":
                try:
                    custom_seq = [float(x) for x in self.c2_custom_seq_var.get().replace(",", " ").split() if x.strip()]
                except ValueError:
                    custom_seq = None
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            integration_rows = []
            for rec in paired:
                s1, s2 = rec["slot_index"], rec["axis2_slot_index"]
                m_info = c2_proc.merge_dual_axis_channel(
                    rec["series_axis1"], rec["series_axis2"], custom_accel_seq=custom_seq, fixed_step_g=fixed_step
                )
                zb = m_info.get("zero_bias_lsb")
                fit_r = m_info.get("fit_result")
                steps = m_info.get("merged_step_means", [])
                ax1_m = an1.get(s1, {}).get("peak_mean") if rec["series_axis1"] else None
                ax2_m = an2.get(s2, {}).get("peak_mean") if rec["series_axis2"] else None
                integration_rows.append({
                    "工位": s1,
                    "LOT编号": lot_id,
                    "供电板编号": rec["board_id"],
                    "通道编号": rec["sensor_id"],
                    "CAN_ID": rec["can_id"],
                    "通道号": f"0x25{chr(64 + rec['board_id'])}",
                    "芯片编号_HEX": rec["device_code_11"],
                    "工装类别": rec["fixture_type"],
                    "双轴合并台阶数": len(steps),
                    "合并台阶均值_LSB": " | ".join([f"{v:.2f}" for v in steps]) if steps else "-",
                    "零偏_LSB": f"{zb:.2f}" if zb is not None else "-",
                    "拟合灵敏度_LSB_per_g": f"{fit_r['slope_lsb_per_g']:.4f}" if fit_r else "-",
                    "非线性度_pct": f"{fit_r['max_nonlinearity_pct']:.3f}%" if fit_r else "-",
                    "Axis1_峰值_LSB": f"{ax1_m:.2f}" if ax1_m is not None else "-",
                    "Axis2_峰值_LSB": f"{ax2_m:.2f}" if ax2_m is not None else "-",
                    "检验结论": "Passed" if (rec["is_valid"] and len(steps) > 0) else "Fail",
                    "归档时间": now_str,
                })
            self.c2_mode_a["integration_rows"] = integration_rows

        self.step_c2_exp_ind.set_state("running", self._t("step_running"))
        dirs = self.consolidator.organize_directories(date_str=date_str, lot_id=lot_id, centrifuge_id="Centrifuge2")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        integration_file = os.path.join(
            dirs["calibration_dir"],
            f"CrashSensor_Centrifuge2_Integration_{ts}_{lot_id}.csv"
        )

        self.consolidator._write_csv(integration_file, integration_rows)
        self.step_c2_exp_ind.set_state("success", self._t("step_success"))
        self.log(f"[Centrifuge 2 整合报表] 已生成真实双轴合流 Integration 文件 ({len(integration_rows)} 条): {os.path.abspath(integration_file)}")

        # 需求 4: 刷新顶部良率显示
        self.refresh_top_yield()

        messagebox.showinfo("导出成功", f"Centrifuge2 Integration 整合测试报表已生成:\n{os.path.abspath(integration_file)}")

    # --- Centrifuge 2 补测方法 ---
    def _c2_clear_rework_paths(self):
        self.c2_rework_list_path_var.set("")
        self.c2_rework_can_path_var.set("")
        self.c2_mode_b["rework_list_file"] = None
        self.c2_mode_b["rework_can_file"] = None
        self.step_c2_rw_1_ind.set_state("pending", self._t("step_pending"))
        self.step_c2_rw_2_ind.set_state("pending", self._t("step_pending"))
        self.step_c2_rw_3_ind.set_state("pending", self._t("step_pending"))
        if hasattr(self, "c2_rw_channel_matrix"):
            self.c2_rw_channel_matrix.reset_all()
        self.refresh_top_yield()

    def _c2_select_rework_list(self):
        path = self._browse_file(self.c2_rework_list_path_var, "选择 Centrifuge2 待复测清单 CSV")
        if path:
            self.c2_mode_b["rework_list_file"] = path
            self.c2_rework_list_path_var.set(path)
            try:
                df = pd.read_csv(path, dtype=str)
                count = len(df)
                slots = []
                codes = []
                for _, r in df.iterrows():
                    b = r.get("供电板编号")
                    s = r.get("通道编号")
                    c = r.get("芯片编号_HEX")
                    if b and s:
                        slots.append(f"板{b}-通{s}")
                    if c:
                        codes.append(str(c))
                self.c2_mode_b["whitelist_slots"] = slots
                self.c2_mode_b["whitelist_devices"] = codes
                self.step_c2_rw_1_ind.set_state("success", self._t("step_success"))
                self.log(f"[Centrifuge 2 白名单锁定] 载入 {count} 个工位白名单: {os.path.abspath(path)}")
            except Exception as e:
                self.step_c2_rw_1_ind.set_state("error", self._t("step_failed"))
                messagebox.showerror("读取错误", f"无法解析清单: {str(e)}")

    def _c2_select_rework_can(self):
        path = self._browse_file(self.c2_rework_can_path_var, "选择 Centrifuge2 补测 CAN 数据 CSV")
        if path:
            self.c2_mode_b["rework_can_file"] = path
            self.c2_rework_can_path_var.set(path)
            self.step_c2_rw_2_ind.set_state("success", self._t("step_success"))
            self.log(f"[Centrifuge 2] 载入补测 CAN 数据: {os.path.abspath(path)}")

    def _c2_run_rework(self):
        rework_list_file = self.c2_rework_list_path_var.get().strip() or self.c2_mode_b.get("rework_list_file")
        rework_can_file = self.c2_rework_can_path_var.get().strip() or self.c2_mode_b.get("rework_can_file")

        if not rework_list_file or not os.path.exists(rework_list_file):
            picked = self._browse_file(self.c2_rework_list_path_var, "选择 Centrifuge2 待复测清单 CSV")
            if not picked or not os.path.exists(picked):
                return
            rework_list_file = picked
            self.c2_rework_list_path_var.set(rework_list_file)
            self.c2_mode_b["rework_list_file"] = rework_list_file

        if not rework_can_file or not os.path.exists(rework_can_file):
            picked = self._browse_file(self.c2_rework_can_path_var, "选择 Centrifuge2 补测 CAN 数据 CSV")
            if not picked or not os.path.exists(picked):
                return
            rework_can_file = picked
            self.c2_rework_can_path_var.set(rework_can_file)
            self.c2_mode_b["rework_can_file"] = rework_can_file

        try:
            df_wl = self.consolidator._read_processed_data2_dataframe(rework_list_file)
            wl_codes = []
            if df_wl is not None and not df_wl.empty and "芯片编号_HEX" in df_wl.columns:
                for c in df_wl["芯片编号_HEX"].dropna().tolist():
                    cn = self.consolidator.normalize_device_code_12(c)
                    if cn and set(cn) != {"0"}:
                        wl_codes.append(cn)
            self.c2_mode_b["whitelist_devices"] = list(dict.fromkeys(wl_codes))
        except Exception as e:
            self.step_c2_rw_3_ind.set_state("error", self._t("step_failed"))
            messagebox.showerror("读取错误", f"无法解析 Centrifuge2 待复测清单: {str(e)}")
            return

        try:
            zero_p = float(self.c2_zero_p_var.get())
            zero_n = float(self.c2_zero_n_var.get())
            target_160g = float(self.c2_target_160g_var.get())
            tol_160g = abs(float(self.c2_tol_160g_var.get()))
        except Exception:
            zero_p, zero_n, target_160g, tol_160g = 35.0, -35.0, 320.0, 5.0

        date_str = self.date_var.get().strip()
        lot_raw = self.lot_var.get().strip() or "1"
        lot_id = f"LOT{lot_raw}" if not lot_raw.upper().startswith("LOT") else lot_raw

        self.step_c2_rw_3_ind.set_state("running", self._t("step_running"))
        self.status_var.set("Centrifuge2 补测数据缝合中 (自动识别极性)...")
        self.progress_var.set(30)

        def task():
            self.log(f">>> [Centrifuge 2] 开始执行补测数据解析与缝合 (自动识别极性，阈值 {target_160g:g}±{tol_160g:g} LSB)...")
            try:
                parsed = self.can_parser.parse_can_raw_csv(rework_can_file)
                series_rw = self.can_parser.extract_dynamic_acceleration_series(rework_can_file)
                fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
                c2_proc_rw = self._build_c2_processor(zero_p=zero_p, zero_n=zero_n)
                analysis_rw = c2_proc_rw.analyze_slot_plateaus(series_rw, "Auto", fixture_map)

                whitelist_set = set(self.c2_mode_b.get("whitelist_devices") or [])
                resolved_codes = []
                resolved_details = []
                c2_rw_yield_updates = []

                for s_idx, item in parsed["slots"].items():
                    raw_code = item.get("芯片器件码") or item.get("device_code_11") or ""
                    code = self.consolidator.normalize_device_code_12(raw_code)
                    if not code or set(code) == {"0"}:
                        continue
                    if whitelist_set and code not in whitelist_set:
                        continue
                    b_id, s_id = CentrifugeCANParser.get_slot_from_global_index(s_idx)
                    fixture = "N" if (b_id in (1, 2)) else "P"
                    a_info = analysis_rw.get(s_idx, {})
                    m_rw = a_info.get("peak_mean")
                    mean_0 = a_info.get("plateau_res", {}).get("mean_0")
                    if m_rw is None:
                        c2_rw_yield_updates.append({"chip_code": code, "status": "Fail", "reason": "二次复测无台阶"})
                        continue
                    net_160g = abs(float(m_rw) - float(mean_0 or 0.0))
                    if abs(net_160g - target_160g) > tol_160g:
                        self.log(f"[Centrifuge 2 复测超限] 芯片 {code}: 扣零位幅值={net_160g:.2f} 不在 {target_160g:g}±{tol_160g:g} LSB")
                        c2_rw_yield_updates.append({
                            "chip_code": code,
                            "status": "Fail",
                            "reason": f"二次复测超限({net_160g:.2f}不在{target_160g:g}±{tol_160g:g}LSB)",
                        })
                        continue

                    formula_str = self._format_step_minus_zero(float(m_rw), mean_0)
                    resolved_codes.append(code)
                    c2_rw_yield_updates.append({"chip_code": code, "status": "Pass", "reason": "-"})
                    resolved_details.append({
                        "工位": s_idx,
                        "供电板编号": b_id,
                        "通道编号": s_id,
                        "工装类别": fixture,
                        "芯片编号_HEX": code,
                        "完整32位Hex_UID": item.get("uid_32", "-"),
                        "实测读数_LSB": formula_str or f"{float(m_rw):.2f}",
                        "160g扣零位幅值_LSB": f"{net_160g:.2f}",
                        "目标阈值_LSB": f"{target_160g:g}±{tol_160g:g}",
                        "验证结论": "Passed",
                        "完成时间": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    })

                normal_file = rework_list_file.replace("Rework_List", "Normal_List")
                self.consolidator.update_rework_to_normal_closure(
                    rework_csv_path=rework_list_file,
                    normal_csv_path=normal_file,
                    resolved_device_codes=resolved_codes,
                    resolved_details=resolved_details
                )
                if c2_rw_yield_updates:
                    self.consolidator.upsert_chip_yield_records(
                        c2_rw_yield_updates,
                        date_str=date_str,
                        lot_id=f"{lot_id}_Rework",
                        centrifuge_id="Centrifuge2",
                    )

                self.log(f"[Centrifuge 2 补测完成] 成功修复并闭环 {len(resolved_codes)} 颗器件！")
                self.dispatch_to_main(self._c2_on_rework_done, len(resolved_codes), resolved_details)
            except Exception as e:
                self.log(f"[错误] Centrifuge2 补测异常: {str(e)}")
                self.dispatch_to_main(self.step_c2_rw_3_ind.set_state, "error", self._t("step_failed"))
                self.dispatch_to_main(messagebox.showerror, "补测异常", str(e))
                self.dispatch_to_main(self.status_var.set, "Centrifuge2 补测失败")

        threading.Thread(target=task, daemon=True).start()

    def _c2_on_rework_done(self, count: int, resolved_details=None):
        self.step_c2_rw_3_ind.set_state("success", self._t("step_success"))
        self.progress_var.set(100)
        self.status_var.set("Centrifuge2 补测缝合完成")

        # 需求 5 & 6: 更新 C2 补测通道矩阵
        if hasattr(self, "c2_rw_channel_matrix"):
            self.c2_rw_channel_matrix.set_data_name("补测缝合闭环")
            if resolved_details:
                for item in resolved_details:
                    b_id = int(item.get("供电板编号", 0))
                    s_id = int(item.get("通道编号", 0))
                    dev_c = item.get("芯片编号_HEX", "")
                    r_val = item.get("实测读数_LSB")
                    self.c2_rw_channel_matrix.set_channel_status(b_id, s_id, "pass", dev_code=dev_c, val=r_val)

        self.refresh_top_yield()

        messagebox.showinfo(
            "复测完成",
            f"【Centrifuge 2 补测缝合闭环完成】\n\n"
            f"• 成功修复并通过: {count} 颗芯片\n"
            f"• 状态已同步更新至 Normal_List 归档文件。"
        )

    # =========================================================================
    # 独立工具弹窗：批量精准修改寄存器 TXT (只修改指定寄存器行，如 5b 01 -> 5b 02)
    # =========================================================================
    def _open_register_patch_dialog(self):
        RegisterPatchDialog(self)

    def _open_symmetric_recalc_dialog(self):
        SymmetricRecalcRegisterDialog(self)


class RegisterPatchDialog(tk.Toplevel):
    """
    独立批量寄存器 TXT 精准修改工具窗口:
    - 支持读取整个文件夹内部 TXT 或批量多选 TXT 文件
    - 支持按芯片标定配置目录自动匹配 (5b/5a/58/57/55/54) 或自定义指定修改规则 (如 5b 02)
    - 严格只替换目标寄存器地址行对应的 2 位十六进制值，绝不修改任何其他寄存器行或格式
    """

    def __init__(self, parent_gui: CentrifugeGUI):
        super().__init__(parent_gui.root)
        self.parent_gui = parent_gui
        self.title("批量精准修改寄存器 TXT 工具 (支持二次烧录 3D=D1 / 三次烧录 3D=F1 默认预设及一键提取最新标定TXT)")
        # 修改16-第8项: 增大批量修改TXT弹窗高度并固定底部按钮栏，防止内容过多时底部按钮被裁切看不到
        try:
            scr_h = self.winfo_screenheight()
            dlg_h = min(860, max(740, scr_h - 80))
        except Exception:
            dlg_h = 840
        self.geometry(f"1520x{dlg_h}")
        self.minsize(1200, 720)
        self.transient(parent_gui.root)

        self.selected_files: List[str] = []
        self.include_subdirs_var = tk.BooleanVar(value=False)
        self.mode_var = tk.StringVar(value="custom")  # "per_chip" 或 "custom"
        self.burn_preset_var = tk.StringVar(value="burn2")  # "burn2"(二次烧录 3D=D1 关闭慢偏) 或 "burn3"(三次烧录 3D=F1 开启慢偏)
        self.config_dir_var = tk.StringVar(value=parent_gui.last_cal_reg_dir or "")
        self.output_dir_var = tk.StringVar(value="")
        self.in_place_var = tk.BooleanVar(value=False)

        self._build_dialog()

    def _build_dialog(self):
        pad_x, pad_y = 10, 4

        # 先固定底部执行按钮栏 (side=BOTTOM)，确保“预览首文件修改效果”和“执行批量精准修改”按钮始终可见不被裁切
        f_btn = ttk.Frame(self)
        f_btn.pack(side=tk.BOTTOM, fill=tk.X, padx=pad_x, pady=(4, 8))
        ttk.Button(f_btn, text="预览首文件修改效果", command=self._preview_first, width=20).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(f_btn, text="执行批量精准修改", command=self._execute_batch_patch, width=20).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(f_btn, text="关闭窗口", command=self.destroy, width=12).pack(side=tk.RIGHT)

        # 3. 输出目录设置区 (贴紧底部按钮栏上方)
        f_out = ttk.LabelFrame(self, text=" ③ 输出位置设置 ")
        f_out.pack(side=tk.BOTTOM, fill=tk.X, padx=pad_x, pady=pad_y)

        row_out = ttk.Frame(f_out)
        row_out.pack(fill=tk.X, padx=6, pady=3)
        ttk.Label(row_out, text="输出目录 (留空默认存入源目录/after-calibration，文件名自动为 {芯片码}-after-calibration.txt):").pack(side=tk.LEFT, padx=(0, 6))
        self.entry_out_dir = ttk.Entry(row_out, textvariable=self.output_dir_var, width=36)
        self.entry_out_dir.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row_out, text="浏览...", command=self._pick_output_dir, width=9).pack(side=tk.RIGHT)

        ttk.Checkbutton(
            f_out,
            text="直接原地覆盖修改原 TXT 文件 (勾选后将直接修改所选原文件，请谨慎确认)",
            variable=self.in_place_var,
        ).pack(anchor=tk.W, padx=6, pady=(0, 3))

        # 1. 目标 TXT 文件选择区
        f_files = ttk.LabelFrame(self, text=" ① 选择待修改的寄存器 TXT 文件 (文件夹批量读取 或 多选文件) ")
        f_files.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=(6, pad_y))

        bar = ttk.Frame(f_files)
        bar.pack(fill=tk.X, padx=6, pady=3)
        ttk.Button(bar, text="选择文件夹 (读取全部TXT)", command=self._pick_folder, width=22).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bar, text="批量选择 TXT 文件...", command=self._pick_files, width=20).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bar, text="清空列表", command=self._clear_files, width=10).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Checkbutton(bar, text="包含子文件夹", variable=self.include_subdirs_var).pack(side=tk.LEFT)
        self.lbl_count = ttk.Label(bar, text="已选: 0 个文件", font=FONT_BOLD, foreground="#1565C0")
        self.lbl_count.pack(side=tk.RIGHT, padx=4)

        list_wrap = ttk.Frame(f_files)
        list_wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 4))
        self.file_listbox = tk.Listbox(list_wrap, height=6, font=FONT_CONSOLE)
        sb = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.file_listbox.yview)
        self.file_listbox.configure(yscrollcommand=sb.set)
        self.file_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        # 2. 寄存器修改规则区 (修改19-第1项: 分开设置二次烧录/三次烧录默认配置选项；修改18-第3项: 支持一键提取最新标定TXT)
        f_rules = ttk.LabelFrame(self, text=" ② 寄存器修改配置 (二次烧录 3D=D1 关闭慢偏 / 三次烧录 3D=F1 开启慢偏出货，含全套默认寄存器) ")
        f_rules.pack(side=tk.TOP, fill=tk.BOTH, expand=False, padx=pad_x, pady=pad_y)

        # 修改19-第1项: 二次烧录 / 三次烧录默认配置预设切换栏 (区别仅在于 3D 慢偏开关: 二次 D1 / 三次 F1)
        preset_bar = ttk.Frame(f_rules)
        preset_bar.pack(fill=tk.X, padx=6, pady=(3, 2))
        ttk.Label(preset_bar, text="烧录默认配置预设:", font=FONT_BOLD).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Radiobutton(
            preset_bar,
            text="二次烧录默认 (关闭慢偏测试: 3D D1 + 图3全套默认寄存器)",
            variable=self.burn_preset_var,
            value="burn2",
            command=self._apply_burn_preset,
        ).pack(side=tk.LEFT, padx=(0, 16))
        ttk.Radiobutton(
            preset_bar,
            text="三次烧录默认 (开启慢偏出货: 3D F1 + 图3全套默认寄存器)",
            variable=self.burn_preset_var,
            value="burn3",
            command=self._apply_burn_preset,
        ).pack(side=tk.LEFT)

        mode_bar = ttk.Frame(f_rules)
        mode_bar.pack(fill=tk.X, padx=6, pady=(2, 3))
        ttk.Radiobutton(
            mode_bar,
            text="按指定寄存器映射修改 (可切换二次/三次烧录默认预设或手动编辑)",
            variable=self.mode_var,
            value="custom",
            command=self._refresh_mode_state,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Radiobutton(
            mode_bar,
            text="按芯片标定配置目录自动匹配 (支持多LOT下全部 Calibration_Registers + 附加统一修改寄存器)",
            variable=self.mode_var,
            value="per_chip",
            command=self._refresh_mode_state,
        ).pack(side=tk.LEFT)

        # 默认加载二次烧录预设 (3D D1 关闭慢偏 + 图3全套默认寄存器)
        default_extra_text = CalibrationProcessor.format_preset_extra_text(self.burn_preset_var.get())
        self.f_custom = ttk.Frame(f_rules)
        self.f_custom.pack(fill=tk.X, padx=6, pady=(2, 4))
        hdr_c = ttk.Frame(self.f_custom)
        hdr_c.pack(fill=tk.X)
        ttk.Label(hdr_c, text="每行填写 <2位地址> <新值或+/-偏移>，含 69 -5 >=10 (原值减5最低钳位10，全大写)").pack(side=tk.LEFT)
        ttk.Button(hdr_c, text="从标定配置TXT导入...", command=self._import_rule_txt, width=18).pack(side=tk.RIGHT)
        self.txt_rules = ScrolledText(self.f_custom, height=7, font=FONT_CONSOLE)
        self.txt_rules.pack(fill=tk.X, pady=(2, 0))
        self.txt_rules.insert("1.0", default_extra_text)

        # 模式 A: 按芯片配置目录匹配 + 附加统一修改寄存器 + 一键提取最新标定TXT (修改18-第3项)
        self.f_per_chip = ttk.Frame(f_rules)
        self.f_per_chip.pack(fill=tk.X, padx=6, pady=(2, 4))
        row_pc_dir = ttk.Frame(self.f_per_chip)
        row_pc_dir.pack(fill=tk.X, pady=(0, 3))
        ttk.Label(row_pc_dir, text="标定寄存器配置目录 (支持选单LOT或上层多LOT目录):").pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(row_pc_dir, textvariable=self.config_dir_var, width=40).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row_pc_dir, text="一键提取最新标定TXT...", command=self._extract_latest_cal_txts, width=20).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(row_pc_dir, text="浏览目录...", command=self._pick_config_dir, width=11).pack(side=tk.RIGHT)

        ttk.Label(
            self.f_per_chip,
            text="附加统一修改寄存器 (除 6 处标度因数外同步修改，切换上方二次/三次预设自动同步 3D=D1/F1，全大写):",
        ).pack(anchor=tk.W, pady=(2, 2))
        self.txt_extra_rules = ScrolledText(self.f_per_chip, height=7, font=FONT_CONSOLE)
        self.txt_extra_rules.pack(fill=tk.X)
        self.txt_extra_rules.insert("1.0", default_extra_text)

        if self.config_dir_var.get() and os.path.isdir(self.config_dir_var.get()):
            self.mode_var.set("per_chip")
        self._refresh_mode_state()

    def _apply_burn_preset(self):
        """修改19-第1项: 在二次烧录默认 (3D D1 关闭慢偏) 与三次烧录默认 (3D F1 开启慢偏出货) 之间一键切换"""
        preset_text = CalibrationProcessor.format_preset_extra_text(self.burn_preset_var.get())
        self.txt_rules.delete("1.0", tk.END)
        self.txt_rules.insert("1.0", preset_text)
        self.txt_extra_rules.delete("1.0", tk.END)
        self.txt_extra_rules.insert("1.0", preset_text)

    def _extract_latest_cal_txts(self):
        """修改18-第3项: 从指定历史/多LOT目录一键提取每颗芯片最新标定 TXT 到单个便携迁移文件夹"""
        init_dir = self.config_dir_var.get().strip() or self.parent_gui.data_root
        src_dir = filedialog.askdirectory(
            parent=self,
            title="选择包含标定数据的源文件夹 (如 Centrifuge1/Data_Consolidation/2026)",
            initialdir=init_dir if os.path.exists(init_dir) else None,
        )
        if not src_dir:
            return
        default_dst = os.path.join(src_dir, "Extracted_Latest_Calibration_TXTs")
        dst_dir = filedialog.askdirectory(
            parent=self,
            title="选择提取后存放最新标定 TXT 的目标迁移文件夹 (取消则默认存入源目录下 Extracted_Latest_Calibration_TXTs)",
            initialdir=src_dir,
        )
        target_dir = dst_dir or default_dst
        try:
            res = CalibrationProcessor.extract_latest_calibration_txts(src_dir, target_dir)
        except Exception as e:
            messagebox.showerror("提取失败", f"提取最新标定 TXT 失败:\n{str(e)}", parent=self)
            return

        if res["unique_chips"] <= 0:
            messagebox.showwarning("未找到标定文件", f"在所选目录中未扫描到包含标定寄存器 (5B/5A/58/57/55/54) 的 TXT 文件:\n{src_dir}", parent=self)
            return

        self.config_dir_var.set(res["target_dir"])
        self.mode_var.set("per_chip")
        self._refresh_mode_state()
        self.parent_gui.log(
            f"[一键提取最新标定TXT完成] 扫描有效文件: {res['scanned_files']} | 去重后唯一芯片: {res['unique_chips']} 颗 "
            f"(复测覆盖旧记录: {res['duplicate_overwritten']} 次) -> {res['target_dir']}"
        )
        messagebox.showinfo(
            "提取完成",
            f"已成功提取全部芯片最新标定 TXT 至单个迁移文件夹！\n\n"
            f"• 扫描有效标定文件数: {res['scanned_files']}\n"
            f"• 去重后唯一芯片数: {res['unique_chips']} 颗\n"
            f"• 复测自动保留最新覆盖次数: {res['duplicate_overwritten']} 次\n"
            f"• 迁移输出目录 (已自动填入配置目录):\n{res['target_dir']}",
            parent=self,
        )
        try:
            os.startfile(res["target_dir"])
        except Exception:
            pass

    def _refresh_mode_state(self):
        if self.mode_var.get() == "per_chip":
            self.f_custom.pack_forget()
            self.f_per_chip.pack(fill=tk.X, padx=6, pady=(4, 6))
        else:
            self.f_per_chip.pack_forget()
            self.f_custom.pack(fill=tk.X, padx=6, pady=(2, 6))

    def _add_files(self, paths: List[str]):
        existing = set(self.selected_files)
        for p in paths:
            ap = os.path.abspath(p)
            if os.path.isfile(ap) and ap.lower().endswith(".txt") and ap not in existing:
                self.selected_files.append(ap)
                existing.add(ap)
        self.file_listbox.delete(0, tk.END)
        for p in self.selected_files:
            self.file_listbox.insert(tk.END, p)
        self.lbl_count.config(text=f"已选: {len(self.selected_files)} 个文件")

    def _pick_folder(self):
        init_dir = self.parent_gui.data_root if os.path.exists(self.parent_gui.data_root) else None
        folder = filedialog.askdirectory(parent=self, title="选择包含寄存器 TXT 的文件夹", initialdir=init_dir)
        if not folder:
            return
        found = []
        if self.include_subdirs_var.get():
            for dp, _, fns in os.walk(folder):
                for fn in sorted(fns):
                    if fn.lower().endswith(".txt"):
                        found.append(os.path.join(dp, fn))
        else:
            for fn in sorted(os.listdir(folder)):
                if fn.lower().endswith(".txt"):
                    found.append(os.path.join(folder, fn))
        self._add_files(found)

    def _pick_files(self):
        init_dir = self.parent_gui.data_root if os.path.exists(self.parent_gui.data_root) else None
        paths = filedialog.askopenfilenames(
            parent=self,
            title="批量选择待修改的寄存器 TXT 文件",
            initialdir=init_dir,
            filetypes=[("TXT 文件", "*.txt"), ("所有文件", "*.*")],
        )
        if paths:
            self._add_files(list(paths))

    def _clear_files(self):
        self.selected_files.clear()
        self.file_listbox.delete(0, tk.END)
        self.lbl_count.config(text="已选: 0 个文件")

    def _pick_config_dir(self):
        init_dir = self.config_dir_var.get() or self.parent_gui.data_root
        folder = filedialog.askdirectory(parent=self, title="选择芯片标定寄存器配置目录", initialdir=init_dir)
        if folder:
            self.config_dir_var.set(folder)

    def _pick_output_dir(self):
        init_dir = self.output_dir_var.get() or self.parent_gui.data_root
        folder = filedialog.askdirectory(parent=self, title="选择修改后 TXT 输出目录", initialdir=init_dir)
        if folder:
            self.output_dir_var.set(folder)

    def _import_rule_txt(self):
        init_dir = self.parent_gui.last_cal_reg_dir or self.parent_gui.data_root
        path = filedialog.askopenfilename(
            parent=self,
            title="导入单颗芯片寄存器配置 TXT",
            initialdir=init_dir,
            filetypes=[("TXT 文件", "*.txt"), ("所有文件", "*.*")],
        )
        if not path:
            return
        reg_map = CalibrationProcessor.parse_register_config_file(path)
        if not reg_map:
            messagebox.showwarning("提示", "所选文件中未解析出有效的 `<2位地址> <2位数值>` 配置行！", parent=self)
            return
        self.txt_rules.delete("1.0", tk.END)
        self.txt_rules.insert("1.0", CalibrationProcessor.format_register_config_text(reg_map))

    def _collect_patch_params(self):
        if not self.selected_files:
            messagebox.showwarning("提示", "请先选择文件夹或批量选择待修改的 TXT 文件！", parent=self)
            return None

        mode = self.mode_var.get()
        global_updates = None
        per_chip_dir = None

        if mode == "per_chip":
            per_chip_dir = self.config_dir_var.get().strip() or None
            # 读取附加统一修改寄存器 (默认 3D F1 / 3A 24 / 39 0E / 37 00 / 36 00)
            extra_text = self.txt_extra_rules.get("1.0", tk.END) if hasattr(self, "txt_extra_rules") else "3D F1\n"
            global_updates = CalibrationProcessor.parse_register_config_text(extra_text) or None
            if per_chip_dir and not os.path.isdir(per_chip_dir):
                messagebox.showwarning("提示", f"所填标定寄存器配置目录不存在:\n{per_chip_dir}", parent=self)
                return None
            # 修改16-第9项: 递归兼容多个 LOT 内部的 Calibration_Registers 目录自动检测；若均无配置文件则回退仅按配置框修改全部器件
            if per_chip_dir:
                indexed_cfgs = CalibrationProcessor.index_per_chip_config_dir(per_chip_dir)
                if not indexed_cfgs:
                    per_chip_dir = None
            if not per_chip_dir and not global_updates:
                messagebox.showwarning("提示", "标定配置目录无文件时，请至少在下方寄存器框内填写一条修改规则 (如 3D F1)！", parent=self)
                return None
        else:
            raw_text = self.txt_rules.get("1.0", tk.END)
            global_updates = CalibrationProcessor.parse_register_config_text(raw_text)
            if not global_updates:
                messagebox.showwarning("提示", "请按 `<2位地址> <2位数值>` 格式输入至少一条寄存器修改规则 (如 3D F1)！", parent=self)
                return None

        out_dir = self.output_dir_var.get().strip() or None
        in_place = bool(self.in_place_var.get())
        return global_updates, per_chip_dir, out_dir, in_place

    def _preview_first(self):
        params = self._collect_patch_params()
        if not params:
            return
        global_updates, per_chip_dir, _, _ = params
        first_file = self.selected_files[0]
        updates = dict(global_updates) if global_updates else {}
        if per_chip_dir:
            # 模拟匹配首个文件 (复用多 LOT Calibration_Registers 递归索引 + 合并附加统一修改寄存器)
            chip_configs = CalibrationProcessor.index_per_chip_config_dir(per_chip_dir)
            stem_u = os.path.splitext(os.path.basename(first_file))[0].upper()
            matched = chip_configs.get(stem_u)
            if matched is None:
                for ck, cfg in chip_configs.items():
                    if ck and (stem_u.startswith(ck) or ck in stem_u):
                        matched = cfg
                        break
            if not matched:
                messagebox.showinfo("预览结果", f"首文件 {os.path.basename(first_file)} 在配置目录(含多LOT下 Calibration_Registers)中未找到匹配芯片配置。", parent=self)
                return
            merged = dict(matched)
            if global_updates:
                merged.update(global_updates)
            updates = merged

        with open(first_file, "r", encoding="utf-8", errors="ignore", newline="") as f:
            orig = f.read()
        _, cnt, changes = CalibrationProcessor.patch_register_txt_content(orig, updates)
        detail = "\n".join(changes) if changes else "(未命中任何待修改寄存器地址)"
        messagebox.showinfo(
            "首文件修改预览 (仅预览未写入)",
            f"文件: {os.path.basename(first_file)}\n命中替换数: {cnt} 处 (其余所有寄存器行完全不变)\n\n变更明细:\n{detail}",
            parent=self,
        )

    def _execute_batch_patch(self):
        params = self._collect_patch_params()
        if not params:
            return
        global_updates, per_chip_dir, out_dir, in_place = params

        if in_place:
            if not messagebox.askyesno(
                "确认原地修改",
                f"您已勾选【直接原地覆盖修改原文件】，将直接修改选中的 {len(self.selected_files)} 个 TXT 文件中的对应寄存器行。\n\n确定继续吗？",
                parent=self,
            ):
                return

        res = CalibrationProcessor.batch_patch_register_files(
            target_txt_files=self.selected_files,
            global_updates=global_updates,
            per_chip_config_dir=per_chip_dir,
            output_dir=out_dir,
            in_place=in_place,
        )

        self.parent_gui.log(
            f"[批量寄存器修改完成] 总文件: {res['total_files']} | 成功修改: {res['modified_files']} | "
            f"跳过未匹配: {res['skipped_files']} | 累计精准替换: {res['total_replacements']} 处"
        )
        first_out_dir = None
        for d in res["details"]:
            if d["output"] and not first_out_dir:
                first_out_dir = os.path.dirname(d["output"])
            if d["changes"]:
                self.parent_gui.log(f" -> {os.path.basename(d['source'])}: {', '.join(d['changes'])}")

        msg = (
            f"批量寄存器 TXT 精准修改完成！\n\n"
            f"• 处理文件总数: {res['total_files']}\n"
            f"• 成功修改文件数: {res['modified_files']}\n"
            f"• 跳过未匹配文件数: {res['skipped_files']}\n"
            f"• 精准替换寄存器行数: {res['total_replacements']} 处 (未改动任何多余行)"
        )
        if first_out_dir:
            msg += f"\n• 输出目录: {first_out_dir}"
        messagebox.showinfo("批量修改完成", msg, parent=self)
        if first_out_dir and os.path.exists(first_out_dir) and not in_place:
            try:
                os.startfile(first_out_dir)
            except Exception:
                pass


class SymmetricRecalcRegisterDialog(tk.Toplevel):
    """
    独立“对称归零重算寄存器 TXT”工具窗口:
    - 从选中 TXT 读取现有 MAXH(55/54)、MAX(58/57)、MIN(5B/5A)
    - 反推 span_foc = (961 * 2^20) / ratio - 1 与半跨度 a = round(span_foc / 2)
    - 以 32767 (16'h7FFF) 为中心生成对称新配置 (new_min = 32767 - a, new_max = 32767 + a)
    - 严格只修改 55/54/58/57/5B/5A 共 6 字节 (全大写)，保持原文件名存入新文件夹并导出对照 CSV
    """

    def __init__(self, parent_gui: CentrifugeGUI):
        super().__init__(parent_gui.root)
        self.parent_gui = parent_gui
        self.title("对称归零重算寄存器 TXT 工具 (反推半跨度 a，基于 32767±a 仅修改 MAXH/MAX/MIN)")
        try:
            scr_h = self.winfo_screenheight()
            dlg_h = min(820, max(680, scr_h - 80))
        except Exception:
            dlg_h = 780
        self.geometry(f"1340x{dlg_h}")
        self.minsize(1060, 660)
        self.transient(parent_gui.root)

        self.selected_files: List[str] = []
        self.include_subdirs_var = tk.BooleanVar(value=False)
        self.output_dir_var = tk.StringVar(value="")
        self.export_csv_var = tk.BooleanVar(value=True)
        self.in_place_var = tk.BooleanVar(value=False)

        self._build_dialog()

    def _build_dialog(self):
        pad_x, pad_y = 10, 4

        # 先固定底部操作栏，确保按钮在任何分辨率下都不被裁切
        f_btn = ttk.Frame(self)
        f_btn.pack(side=tk.BOTTOM, fill=tk.X, padx=pad_x, pady=(4, 8))
        ttk.Button(f_btn, text="预览首文件重算效果", command=self._preview_first, width=20).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(f_btn, text="执行批量对称归零重算", command=self._execute_batch_recalc, width=22).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(f_btn, text="关闭窗口", command=self.destroy, width=12).pack(side=tk.RIGHT)

        # ③ 输出设置区 (贴紧底部按钮上方)
        f_out = ttk.LabelFrame(self, text=" ③ 输出目录与对照 CSV 设置 (保持原文件名不变，新建文件夹存储) ")
        f_out.pack(side=tk.BOTTOM, fill=tk.X, padx=pad_x, pady=pad_y)

        row_out = ttk.Frame(f_out)
        row_out.pack(fill=tk.X, padx=6, pady=3)
        ttk.Label(
            row_out,
            text="输出目录 (留空默认在源目录下新建 symmetric-recalc 文件夹，保持原文件名不变):",
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.entry_out_dir = ttk.Entry(row_out, textvariable=self.output_dir_var, width=36)
        self.entry_out_dir.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row_out, text="浏览...", command=self._pick_output_dir, width=9).pack(side=tk.RIGHT)

        row_opts = ttk.Frame(f_out)
        row_opts.pack(fill=tk.X, padx=6, pady=(0, 3))
        ttk.Checkbutton(
            row_opts,
            text="同时导出汇总对照 CSV (记录每个文件的 span_foc、半跨度 a、原中点零偏及新旧 MAXH/MAX/MIN)",
            variable=self.export_csv_var,
        ).pack(side=tk.LEFT, padx=(0, 18))
        ttk.Checkbutton(
            row_opts,
            text="直接原地覆盖修改原 TXT 文件 (请谨慎勾选)",
            variable=self.in_place_var,
        ).pack(side=tk.LEFT)

        # 算法说明条
        f_info = ttk.LabelFrame(self, text=" 算法规则说明 (严格仅修改 MAXH:55/54、MAX:58/57、MIN:5B/5A 共 6 字节，全部大写) ")
        f_info.pack(side=tk.TOP, fill=tk.X, padx=pad_x, pady=(6, pad_y))
        ttk.Label(
            f_info,
            text=(
                "1) 读取原 55/54(MAXH) 与 58/57(MAX) 拼装 32 位 ratio，反推原跨度 span_foc = 961*2^20 / ratio - 1，计算半跨度 a = round(span_foc / 2)；\n"
                "2) 以 32767 (16'h7FFF) 为中心对称生成: new_min = 32767 - a (写入 5B/5A)，new_max = 32767 + a，同步重算 new_ratio (写入 55/54 与 58/57)；\n"
                "3) 严格不动 3D/3A/39/37/36/69 及任何其他寄存器、注释和换行符；自动跳过缺失地址或未标定默认文件 (3C10/0000)。"
            ),
            foreground="#263238",
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=8, pady=4)

        # ① 文件选择区
        f_files = ttk.LabelFrame(self, text=" ① 选择待对称重算的寄存器 TXT 文件 (文件夹批量读取 或 多选文件) ")
        f_files.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=pad_y)

        bar = ttk.Frame(f_files)
        bar.pack(fill=tk.X, padx=6, pady=3)
        ttk.Button(bar, text="选择文件夹 (读取全部TXT)", command=self._pick_folder, width=22).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bar, text="批量选择 TXT 文件...", command=self._pick_files, width=20).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bar, text="清空列表", command=self._clear_files, width=10).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Checkbutton(bar, text="包含子文件夹", variable=self.include_subdirs_var).pack(side=tk.LEFT)
        self.lbl_count = ttk.Label(bar, text="已选: 0 个文件", font=FONT_BOLD, foreground="#1565C0")
        self.lbl_count.pack(side=tk.RIGHT, padx=4)

        list_wrap = ttk.Frame(f_files)
        list_wrap.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 4))
        self.file_listbox = tk.Listbox(list_wrap, height=7, font=FONT_CONSOLE)
        sb = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self.file_listbox.yview)
        self.file_listbox.configure(yscrollcommand=sb.set)
        self.file_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        # ② 预览与执行明细区
        f_preview = ttk.LabelFrame(self, text=" ② 反推计算预览与批量执行明细 ")
        f_preview.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=pad_y)
        self.txt_preview = ScrolledText(f_preview, height=9, font=FONT_CONSOLE, state="disabled")
        self.txt_preview.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

    def _set_preview_text(self, text: str):
        self.txt_preview.configure(state="normal")
        self.txt_preview.delete("1.0", tk.END)
        self.txt_preview.insert("1.0", text)
        self.txt_preview.configure(state="disabled")

    def _add_files(self, paths: List[str]):
        existing = set(self.selected_files)
        for p in paths:
            ap = os.path.abspath(p)
            if os.path.isfile(ap) and ap.lower().endswith(".txt") and ap not in existing:
                self.selected_files.append(ap)
                existing.add(ap)
        self.file_listbox.delete(0, tk.END)
        for p in self.selected_files:
            self.file_listbox.insert(tk.END, p)
        self.lbl_count.config(text=f"已选: {len(self.selected_files)} 个文件")

    def _pick_folder(self):
        init_dir = self.parent_gui.data_root if os.path.exists(self.parent_gui.data_root) else None
        folder = filedialog.askdirectory(parent=self, title="选择包含寄存器 TXT 的文件夹", initialdir=init_dir)
        if not folder:
            return
        found = []
        if self.include_subdirs_var.get():
            for dp, dirnames, fns in os.walk(folder):
                # 避免把输出子目录再次纳入扫描
                dirnames[:] = [d for d in dirnames if d.lower() != "symmetric-recalc"]
                for fn in sorted(fns):
                    if fn.lower().endswith(".txt"):
                        found.append(os.path.join(dp, fn))
        else:
            for fn in sorted(os.listdir(folder)):
                if fn.lower().endswith(".txt"):
                    found.append(os.path.join(folder, fn))
        self._add_files(found)

    def _pick_files(self):
        init_dir = self.parent_gui.data_root if os.path.exists(self.parent_gui.data_root) else None
        paths = filedialog.askopenfilenames(
            parent=self,
            title="批量选择待对称重算的寄存器 TXT 文件",
            initialdir=init_dir,
            filetypes=[("TXT 文件", "*.txt"), ("所有文件", "*.*")],
        )
        if paths:
            self._add_files(list(paths))

    def _clear_files(self):
        self.selected_files.clear()
        self.file_listbox.delete(0, tk.END)
        self.lbl_count.config(text="已选: 0 个文件")
        self._set_preview_text("")

    def _pick_output_dir(self):
        init_dir = self.output_dir_var.get() or self.parent_gui.data_root
        folder = filedialog.askdirectory(parent=self, title="选择重算后 TXT 输出目录", initialdir=init_dir)
        if folder:
            self.output_dir_var.set(folder)

    def _preview_first(self):
        if not self.selected_files:
            messagebox.showwarning("提示", "请先选择文件夹或批量选择待重算的寄存器 TXT 文件！", parent=self)
            return

        first_file = self.selected_files[0]
        with open(first_file, "r", encoding="utf-8", errors="ignore", newline="") as f:
            orig_text = f.read()

        const_num = getattr(self.parent_gui.cal_processor, "const_numerator", CalibrationProcessor.DEFAULT_CONST_NUMERATOR)
        calc = CalibrationProcessor.recalculate_symmetric_registers_from_txt_content(
            orig_text,
            const_numerator=const_num,
        )
        if not calc.get("ok"):
            err_msg = f"首文件 {os.path.basename(first_file)} 无法反推重算:\n{calc.get('error', '未知错误')}"
            self._set_preview_text(err_msg)
            messagebox.showwarning("首文件校验未通过", err_msg, parent=self)
            return

        detail_lines = [
            f"【首文件对称归零重算预览 (仅预览未写入)】",
            f"文件: {os.path.basename(first_file)}",
            f"原寄存器: MIN(5B5A)={calc['old_min_hex']} ({calc['old_min_u16']}) | "
            f"MAXH(5554)={calc['old_maxh_hex']} | MAX(5857)={calc['old_max_hex']} | RATIO={calc['old_ratio_hex']}",
            f"反推参数: span_foc={calc['inferred_span_foc']:.2f} | 半跨度 a={calc['half_span_a']:.2f} -> 取整 a_int={calc['half_span_a_int']}",
            f"零位校验: 原中点={calc['old_mid_foc']:.2f} (相对32767偏差 {calc['old_mid_offset']:+.2f}) -> 新中点=32767.00 (偏差 0.00)",
            f"新对称值: new_min=32767-{calc['half_span_a_int']}={calc['new_min_u16']} ({calc['new_min_hex']}) | "
            f"new_max=32767+{calc['half_span_a_int']}={calc['new_max_foc']} ({calc['new_max_foc_hex']}) | "
            f"new_ratio={calc['new_ratio_hex']} (MAXH={calc['new_maxh_hex']}, MAX={calc['new_max_hex']})",
            f"仅修改 6 字节 ({calc['replaced_count']} 处，其余所有寄存器行完全不变):",
        ]
        for ch in calc["changes"]:
            detail_lines.append(f"  • {ch}")

        preview_str = "\n".join(detail_lines)
        self._set_preview_text(preview_str)
        messagebox.showinfo("首文件重算预览", preview_str, parent=self)

    def _execute_batch_recalc(self):
        if not self.selected_files:
            messagebox.showwarning("提示", "请先选择文件夹或批量选择待重算的寄存器 TXT 文件！", parent=self)
            return

        in_place = bool(self.in_place_var.get())
        out_dir = self.output_dir_var.get().strip() or None
        export_csv = bool(self.export_csv_var.get())

        if in_place:
            if not messagebox.askyesno(
                "确认原地覆盖",
                f"您已勾选【直接原地覆盖修改原 TXT 文件】，将直接重写选中 {len(self.selected_files)} 个文件中的 55/54/58/57/5B/5A。\n\n确定继续吗？",
                parent=self,
            ):
                return

        const_num = getattr(self.parent_gui.cal_processor, "const_numerator", CalibrationProcessor.DEFAULT_CONST_NUMERATOR)
        res = CalibrationProcessor.batch_recalculate_symmetric_register_files(
            target_txt_files=self.selected_files,
            output_dir=out_dir,
            in_place=in_place,
            const_numerator=const_num,
            export_summary_csv=export_csv,
        )

        self.parent_gui.log(
            f"[对称归零重算TXT完成] 总文件: {res['total_files']} | 成功重算: {res['modified_files']} | "
            f"跳过异常: {res['skipped_files']} | 精准替换字节: {res['total_replacements']} 处"
        )

        report_lines = [
            f"总文件: {res['total_files']} | 成功重算: {res['modified_files']} | 跳过异常: {res['skipped_files']} | 累计替换: {res['total_replacements']} 处"
        ]
        if res.get("output_dir"):
            report_lines.append(f"输出目录: {res['output_dir']}")
        if res.get("summary_csv"):
            report_lines.append(f"汇总对照CSV: {res['summary_csv']}")
            self.parent_gui.log(f" -> 对照 CSV 已导出: {res['summary_csv']}")
        report_lines.append("-" * 90)

        for d in res["details"]:
            fname = os.path.basename(d["source"])
            calc = d.get("calc") or {}
            if calc.get("ok"):
                line = (
                    f"[OK] {fname} | a={calc['half_span_a_int']} | "
                    f"MIN:{calc['old_min_hex']}->{calc['new_min_hex']} | "
                    f"MAXH:{calc['old_maxh_hex']}->{calc['new_maxh_hex']} | "
                    f"MAX:{calc['old_max_hex']}->{calc['new_max_hex']} | "
                    f"原中点偏移:{calc['old_mid_offset']:+.1f}->0.0"
                )
            else:
                line = f"[SKIP] {fname} | {d['status']}"
            report_lines.append(line)
            self.parent_gui.log(f" -> {line}")

        self._set_preview_text("\n".join(report_lines))

        msg = (
            f"批量对称归零重算完成！\n\n"
            f"• 处理文件总数: {res['total_files']}\n"
            f"• 成功重算文件数: {res['modified_files']}\n"
            f"• 跳过异常/未标定文件数: {res['skipped_files']}\n"
            f"• 精准替换寄存器字节数: {res['total_replacements']} 处 (仅修改 55/54/58/57/5B/5A)"
        )
        if res.get("output_dir"):
            msg += f"\n• 输出目录: {res['output_dir']}"
        if res.get("summary_csv"):
            msg += f"\n• 对照 CSV: {os.path.basename(res['summary_csv'])}"

        messagebox.showinfo("对称归零重算完成", msg, parent=self)
        if res.get("output_dir") and os.path.exists(res["output_dir"]) and not in_place:
            try:
                os.startfile(res["output_dir"])
            except Exception:
                pass


def main():
    root = tk.Tk()
    app = CentrifugeGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
