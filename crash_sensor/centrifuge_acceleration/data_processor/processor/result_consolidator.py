"""
CrashSensor 结果整合引擎、数据缝合器 (Data Merger) 与三清单良率闭环管理器
1. 以芯片编号_HEX / UID 为主键进行跨批次 Join 缝合
2. A/B 夹具物理受力极性对齐 (Axis1 A正B负, Axis2 A负B正)
3. 规范 Data_Consolidation 目录组织 (LOTn / Rework_Lot)
4. 三清单 (Normal_List, Rework_List, AbnormalFunction_List) 去重与生命周期流转
"""

import os
import re
import csv
import json
import datetime
from typing import Dict, List, Optional, Tuple, Any
import pandas as pd


class DataMerger:
    """
    数据缝合引擎:
    负责将 LOTn 原始批次中缺轴的数据与 Rework_Lot 补测数据进行主键 Join 缝合，
    并在物理层校准 A/B 工装翻转后的受力符号。
    """

    @staticmethod
    def resolve_physical_polarity(fixture_type: str, test_axis: str, raw_reading: float) -> float:
        """
        根据工装类型与轴向对齐真实物理受力符号 (需求 8):
        - 25C / 25D 为正向区域 (P): Axis1 为正向 (+), Axis2 翻转为负向 (-)
        - 25A / 25B 为负向区域 (N): Axis1 为负向 (-), Axis2 翻转为正向 (+)
        """
        f_type = fixture_type.strip().upper()
        is_pos_fixture = f_type in ("P", "POSITIVE", "B")  # 兼容旧代码 B 对应正向区
        axis = test_axis.strip()
        val = abs(raw_reading)

        if axis == "Axis1":
            return val if is_pos_fixture else -val
        elif axis == "Axis2":
            return -val if is_pos_fixture else val
        return raw_reading

    def merge_lot_with_rework(
        self,
        lot_df: pd.DataFrame,
        rework_df: pd.DataFrame,
        rework_axis: str,
        join_key: str = "device_code_11"
    ) -> pd.DataFrame:
        """
        将补测数据依据 join_key 缝合进主数据表中
        """
        merged = lot_df.copy()
        if rework_df.empty:
            return merged

        rework_map = {}
        for _, r_row in rework_df.iterrows():
            key = r_row.get(join_key)
            if key and str(key) != "00000000000":
                rework_map[str(key)] = r_row

        for idx, row in merged.iterrows():
            key = str(row.get(join_key, ""))
            if key in rework_map:
                r_item = rework_map[key]
                fixture = row.get("fixture_type", "A")
                raw_val = r_item.get("rework_reading", None)

                if raw_val is not None and not pd.isna(raw_val):
                    corrected_val = self.resolve_physical_polarity(fixture, rework_axis, float(raw_val))
                    if rework_axis == "Axis1":
                        merged.at[idx, "Axis1_Mean"] = corrected_val
                    elif rework_axis == "Axis2":
                        merged.at[idx, "Axis2_Mean"] = corrected_val
                    merged.at[idx, "rework_status"] = "Resolved"

        return merged


class ResultConsolidator:
    """
    测试结果分类汇总与三清单良率闭环管理器
    """

    def __init__(self, base_output_dir: str = "Data_Consolidation"):
        self.base_output_dir = base_output_dir
        self.merger = DataMerger()

    def organize_directories(
        self,
        date_str: Optional[str] = None,
        lot_id: str = "LOT1",
        centrifuge_id: str = "Centrifuge1"
    ) -> Dict[str, str]:
        """
        初始化符合原厂规范的标准目录树 (图 5/8、图 4/8):
        {base_output_dir}/
          |--Centrifuge1/
          |   |--Data_Consolidation/
          |   |   |--{YYYY}/                # 按照年建立文件夹 (如 2026)
          |   |   |   |--{MM}/              # 按照月份建立文件夹 (如 09)
          |   |   |   |   |--{DD}/          # 按照日建立文件夹 (如 07)，存放当日三清单
          |   |   |   |   |--Normal_Lot/    # 流水线正常批次数据文件夹
          |   |   |   |   |   |--{lot_id}/  # 按照 LOT 批次建立文件夹
          |   |   |   |   |--Rework_Lot/    # 补测数据文件夹
          |   |   |   |   |   |--{lot_id}/
          |   |--Data_Calibration/
          |   |   |--{YYYY}/
          |   |   |   |--{MM}/              # 存放标定测试汇总数据
        """
        if not date_str:
            now = datetime.datetime.now()
            year = now.strftime("%Y")
            month = now.strftime("%m")
            day = now.strftime("%d")
        else:
            clean = date_str.replace("-", "").replace("_", "")
            year = clean[:4] if len(clean) >= 4 else "2026"
            month = clean[4:6] if len(clean) >= 6 else "09"
            day = clean[6:8] if len(clean) >= 8 else "07"

        cent_root = os.path.join(self.base_output_dir, centrifuge_id)
        consolidation_root = os.path.join(cent_root, "Data_Consolidation")
        month_root = os.path.join(consolidation_root, year, month)
        daily_dir = os.path.join(month_root, day)

        # 核心架构调整：Normal_Lot 与 Rework_Lot 全部归档在同日的 daily_dir 下
        normal_lot_root = os.path.join(daily_dir, "Normal_Lot")
        normal_lot_dir = os.path.join(normal_lot_root, lot_id)

        rework_lot_root = os.path.join(daily_dir, "Rework_Lot")
        rework_lot_dir = os.path.join(rework_lot_root, lot_id)

        calibration_dir = os.path.join(cent_root, "Data_Calibration", year, month)

        paths = {
            "cent_root": cent_root,
            "consolidation_root": consolidation_root,
            "month_root": month_root,
            "daily_dir": daily_dir,
            "normal_lot_root": normal_lot_root,
            "normal_lot_dir": normal_lot_dir,
            "lot_root": normal_lot_dir,         # 兼容别名
            "rework_lot_root": rework_lot_root,
            "rework_lot_dir": rework_lot_dir,
            "rework_root": rework_lot_dir,      # 兼容别名
            "calibration_dir": calibration_dir,
            "year": year,
            "month": month,
            "day": day,
        }

        for k, p in paths.items():
            if k not in ("year", "month", "day"):
                os.makedirs(p, exist_ok=True)

        return paths

    def classify_devices(
        self,
        tested_devices: List[Dict],
        calibration_processor=None
    ) -> Tuple[List[Dict], List[Dict], List[Dict]]:
        """
        对器件进行初始分流 (严格遵循图 4/8 Pass/Fail 分类与字段规范):
        - normal_list: 双轴数据齐全且标定通过
        - rework_list: 单轴缺失或接触不良，等待复测 (记录工位, LOT, CAN_ID, 通道号0x25X, UID, 器件编号, 区分Positive/Negative, 状态:Fail)
        - abnormal_list: 报文错误、通信故障、硬件损坏或 Span 门禁拦截
        """
        normal_list = []
        rework_list = []
        abnormal_list = []

        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        board_channel_map = {1: "0x25A", 2: "0x25B", 3: "0x25C", 4: "0x25D"}
        board_fixture_type = {1: "N", 2: "N", 3: "P", 4: "P"}

        for dev in tested_devices:
            dev_code = dev.get("device_code_11", "00000000000")
            uid = dev.get("uid_32", "-")
            board_id = dev.get("board_id", 0)
            sensor_id = dev.get("sensor_id", 0)
            raw_fix = str(dev.get("fixture_type", board_fixture_type.get(board_id, "N"))).strip().upper()
            # 需求 8: 25C/25D 为正向区域(P)，25A/25B 为负向区域(N)；工装类型改为 P/N
            fixture = "P" if raw_fix in ("P", "POSITIVE", "B") else "N"
            slot_idx = dev.get("slot_index", (board_id - 1) * 6 + sensor_id - 1 if board_id else 0)
            lot_id = dev.get("lot_id", "LOT1")
            can_id = dev.get("can_id", f"0x1{board_id}{sensor_id}")
            channel_code = board_channel_map.get(board_id, f"0x25{chr(64+board_id) if 1<=board_id<=4 else 'A'}")
            fixture_desc = "Positive" if fixture == "P" else "Negative"

            # 1. 致命硬件或通信异常检查
            if not dev.get("is_valid", False):
                abnormal_list.append({
                    "工位": slot_idx,
                    "LOT编号": lot_id,
                    "CAN_ID": can_id,
                    "通道号": channel_code,
                    "16位芯片器件码": uid,
                    "芯片编号_HEX": dev_code,
                    "器具类型区分": fixture_desc,
                    "工装类别": fixture,
                    "供电板编号": board_id,
                    "通道编号": sensor_id,
                    "异常类型": dev.get("error_type", "通信或链路异常"),
                    "原始错误信息": dev.get("status_msg", "通信异常"),
                    "采集状态": "Fail",
                    "记录时间": now_str,
                })
                continue

            ax1 = dev.get("Axis1_Mean")
            ax2 = dev.get("Axis2_Mean")

            # 2. 单轴缺失检查 -> 汇入 Rework (记录图 4/8 要求的规范字段)
            if ax1 is None and ax2 is not None:
                rework_list.append({
                    "工位": slot_idx,
                    "LOT编号": lot_id,
                    "CAN_ID": can_id,
                    "通道号": channel_code,
                    "16位芯片器件码": uid,
                    "芯片编号_HEX": dev_code,
                    "器具类型区分": fixture_desc,
                    "工装类别": fixture,
                    "供电板编号": board_id,
                    "通道编号": sensor_id,
                    "缺失轴向": "Axis1",
                    "采集状态": "Fail",
                    "失败原因": "缺失 Axis1 数据",
                    "复测状态": "Pending",
                    "记录时间": now_str,
                })
                continue
            elif ax2 is None and ax1 is not None:
                rework_list.append({
                    "工位": slot_idx,
                    "LOT编号": lot_id,
                    "CAN_ID": can_id,
                    "通道号": channel_code,
                    "16位芯片器件码": uid,
                    "芯片编号_HEX": dev_code,
                    "器具类型区分": fixture_desc,
                    "工装类别": fixture,
                    "供电板编号": board_id,
                    "通道编号": sensor_id,
                    "缺失轴向": "Axis2",
                    "采集状态": "Fail",
                    "失败原因": "缺失 Axis2 数据",
                    "复测状态": "Pending",
                    "记录时间": now_str,
                })
                continue
            elif ax1 is None and ax2 is None:
                rework_list.append({
                    "工位": slot_idx,
                    "LOT编号": lot_id,
                    "CAN_ID": can_id,
                    "通道号": channel_code,
                    "16位芯片器件码": uid,
                    "芯片编号_HEX": dev_code,
                    "器具类型区分": fixture_desc,
                    "工装类别": fixture,
                    "供电板编号": board_id,
                    "通道编号": sensor_id,
                    "缺失轴向": "Axis1+Axis2",
                    "采集状态": "Fail",
                    "失败原因": "双轴数据均缺失",
                    "复测状态": "Pending",
                    "记录时间": now_str,
                })
                continue

            ax1_zero = float(dev.get("Axis1_Zero") or 0.0)
            ax2_zero = float(dev.get("Axis2_Zero") or 0.0)

            # 3. 双轴均有数据 -> 依据工装 (P / N) 进行物理受力极性校验门禁
            # 正向工装 P (25C, 25D): Axis1 正向 (>0), Axis2 负向 (<0)
            # 负向工装 N (25A, 25B): Axis1 负向 (<0), Axis2 正向 (>0)
            if fixture == "P":
                if ax1 <= 0 or ax2 >= 0:
                    abnormal_list.append({
                        "工位": slot_idx,
                        "LOT编号": lot_id,
                        "CAN_ID": can_id,
                        "通道号": channel_code,
                        "16位芯片器件码": uid,
                        "芯片编号_HEX": dev_code,
                        "器具类型区分": fixture_desc,
                        "工装类别": fixture,
                        "供电板编号": board_id,
                        "通道编号": sensor_id,
                        "异常类型": "物理极性反转/工装异常",
                        "原始错误信息": f"正向区(P)极性不符: Axis1={ax1:.1f}(需>0), Axis2={ax2:.1f}(需<0)",
                        "采集状态": "Fail",
                        "记录时间": now_str,
                    })
                    continue
                pos_val = ax1
                neg_val = ax2
                pos_zero = ax1_zero
                neg_zero = ax2_zero
            else:
                if ax2 <= 0 or ax1 >= 0:
                    abnormal_list.append({
                        "工位": slot_idx,
                        "LOT编号": lot_id,
                        "CAN_ID": can_id,
                        "通道号": channel_code,
                        "16位芯片器件码": uid,
                        "芯片编号_HEX": dev_code,
                        "器具类型区分": fixture_desc,
                        "工装类别": fixture,
                        "供电板编号": board_id,
                        "通道编号": sensor_id,
                        "异常类型": "物理极性反转/工装异常",
                        "原始错误信息": f"负向区(N)极性不符: Axis2={ax2:.1f}(需>0), Axis1={ax1:.1f}(需<0)",
                        "采集状态": "Fail",
                        "记录时间": now_str,
                    })
                    continue
                pos_val = ax2
                neg_val = ax1
                pos_zero = ax2_zero
                neg_zero = ax1_zero

            if calibration_processor:
                try:
                    reg_info = {}
                    if hasattr(calibration_processor, "calculate_calibration_registers"):
                        reg_info = calibration_processor.calculate_calibration_registers(
                            pos_val, neg_val, pos_zero_mean=pos_zero, neg_zero_mean=neg_zero
                        )
                        span = reg_info["span"]
                        adj_hex = reg_info.get("adj_max_hex", "-")
                    else:
                        _, adj_hex, span = calibration_processor.calculate_adj(
                            pos_val, neg_val, pos_zero_mean=pos_zero, neg_zero_mean=neg_zero
                        )
                    reg_bytes = reg_info.get("register_bytes", {})
                    net_pos = reg_info.get("net_pos_160g", pos_val - pos_zero)
                    net_neg = reg_info.get("net_neg_160g", neg_val - neg_zero)
                    normal_list.append({
                        "工位": slot_idx,
                        "LOT编号": lot_id,
                        "CAN_ID": can_id,
                        "通道号": channel_code,
                        "16位芯片器件码": uid,
                        "芯片编号_HEX": dev_code,
                        "器具类型区分": fixture_desc,
                        "工装类别": fixture,
                        "供电板编号": board_id,
                        "通道编号": sensor_id,
                        "Axis1_均值": f"{ax1:.2f}",
                        "Axis1_零位均值": f"{ax1_zero:.2f}",
                        "Axis2_均值": f"{ax2:.2f}",
                        "Axis2_零位均值": f"{ax2_zero:.2f}",
                        "+160g扣零偏净值": f"{net_pos:.2f}",
                        "-160g扣零偏净值": f"{net_neg:.2f}",
                        "Span": f"{span:.2f}",
                        "min_foc_16bit": reg_info.get("min_foc_16bit", "-"),
                        "max_foc_16bit": reg_info.get("max_foc_16bit", "-"),
                        "ADJ_HEX": adj_hex,
                        "ADJ_MIN_HEX(5B5A)": reg_info.get("adj_min_hex", "-"),
                        "ADJ_MAX_HEX(5857)": reg_info.get("adj_max_hex", "-"),
                        "ADJ_MAXH_HEX(5554)": reg_info.get("adj_maxh_hex", "-"),
                        "ADJ_32_HEX": reg_info.get("adj_32_hex", "-"),
                        "Reg_5b": reg_bytes.get("5b", "-"),
                        "Reg_5a": reg_bytes.get("5a", "-"),
                        "Reg_58": reg_bytes.get("58", "-"),
                        "Reg_57": reg_bytes.get("57", "-"),
                        "Reg_55": reg_bytes.get("55", "-"),
                        "Reg_54": reg_bytes.get("54", "-"),
                        "Reg_64": reg_bytes.get("64", "03"),
                        "Reg_63": reg_bytes.get("63", "E8"),
                        "Reg_61": reg_bytes.get("61", "00"),
                        "Reg_60": reg_bytes.get("60", "0A"),
                        "Reg_5e": reg_bytes.get("5e", "07"),
                        "Reg_5d": reg_bytes.get("5d", "DF"),
                        "Reg_4b": reg_bytes.get("4b", "14"),
                        "Reg_49": reg_bytes.get("49", "00"),
                        "Reg_40": reg_bytes.get("40", "24"),
                        "Reg_3f": reg_bytes.get("3f", "82"),
                        "Reg_3d": reg_bytes.get("3d", "D1"),
                        "Reg_3a": reg_bytes.get("3a", "24"),
                        "Reg_39": reg_bytes.get("39", "0E"),
                        "Reg_37": reg_bytes.get("37", "00"),
                        "Reg_36": reg_bytes.get("36", "00"),
                        "Reg_33": reg_bytes.get("33", "10"),
                        "Reg_69": reg_bytes.get("69", "-5 >=10"),
                        "状态": "Passed",
                        "完成时间": now_str,
                    })
                except Exception as e:
                    span_val = ((pos_val - pos_zero) - (neg_val - neg_zero)) * getattr(calibration_processor, "scale_factor", 1.5)
                    abnormal_list.append({
                        "工位": slot_idx,
                        "LOT编号": lot_id,
                        "CAN_ID": can_id,
                        "通道号": channel_code,
                        "16位芯片器件码": uid,
                        "芯片编号_HEX": dev_code,
                        "器具类型区分": fixture_desc,
                        "工装类别": fixture,
                        "供电板编号": board_id,
                        "通道编号": sensor_id,
                        "Axis1_均值": f"{ax1:.2f}",
                        "Axis2_均值": f"{ax2:.2f}",
                        "Span": f"{span_val:.2f}",
                        "异常类型": "Span门禁或标定异常",
                        "原始错误信息": str(e),
                        "采集状态": "Fail",
                        "记录时间": now_str,
                    })
            else:
                normal_list.append({
                    "工位": slot_idx,
                    "LOT编号": lot_id,
                    "CAN_ID": can_id,
                    "通道号": channel_code,
                    "16位芯片器件码": uid,
                    "芯片编号_HEX": dev_code,
                    "器具类型区分": fixture_desc,
                    "工装类别": fixture,
                    "供电板编号": board_id,
                    "通道编号": sensor_id,
                    "Axis1_均值": f"{ax1:.2f}",
                    "Axis2_均值": f"{ax2:.2f}",
                    "Span": "-",
                    "ADJ_HEX": "-",
                    "状态": "Passed",
                    "完成时间": now_str,
                })

        return normal_list, rework_list, abnormal_list

    def export_tri_lists(
        self,
        export_dir: str,
        timestamp: str,
        normal_list: List[Dict],
        rework_list: List[Dict],
        abnormal_list: List[Dict],
        lot_id: Optional[str] = None
    ) -> Dict[str, str]:
        """
        导出当日三份清单 CSV 文件到日目录 (图 4/8、图 5/8 规范):
        - Normal_List_{timestamp}.csv # 当日正常测试完成后的器件
        - Rework_List_{timestamp}.csv # 当日待复测器件
        - AbnormalFunction_List_{timestamp}.csv # 当日数据异常器件
        需求 13: 同一个 lot 重复点击只保留最新日期的，清理历史旧文件
        """
        os.makedirs(export_dir, exist_ok=True)

        # 清理该目录中旧时间戳的三清单文件，确保只保留最新
        try:
            for f in os.listdir(export_dir):
                if f.endswith(".csv") and (
                    f.startswith("Normal_List_") or
                    f.startswith("Rework_List_") or
                    f.startswith("AbnormalFunction_List_")
                ):
                    old_path = os.path.join(export_dir, f)
                    os.remove(old_path)
        except Exception:
            pass

        paths = {
            "normal": os.path.join(export_dir, f"Normal_List_{timestamp}.csv"),
            "rework": os.path.join(export_dir, f"Rework_List_{timestamp}.csv"),
            "abnormal": os.path.join(export_dir, f"AbnormalFunction_List_{timestamp}.csv"),
        }

        self._write_csv(paths["normal"], normal_list)
        self._write_csv(paths["rework"], rework_list)
        self._write_csv(paths["abnormal"], abnormal_list)

        return paths

    def export_calibration_file(
        self,
        calibration_dir: str,
        timestamp: str,
        lot_id: str,
        normal_list: List[Dict],
        centrifuge_id: str = "Centrifuge1"
    ) -> str:
        """
        导出当日/当批次标定测试汇总数据 (图 1/8 脚本 3、图 5/8):
        CrashSensor_Centrifuge1_Calibration_{年月日时分秒}_{LOT{n}}.csv
        需求 13: 同一个 LOT 内只保留最新的标定汇总文件
        """
        os.makedirs(calibration_dir, exist_ok=True)

        # 清理同一 lot_id 历史版本
        try:
            prefix = f"CrashSensor_{centrifuge_id}_Calibration_"
            suffix = f"_{lot_id}.csv"
            for f in os.listdir(calibration_dir):
                if f.startswith(prefix) and f.endswith(suffix):
                    os.remove(os.path.join(calibration_dir, f))
        except Exception:
            pass

        filename = f"CrashSensor_{centrifuge_id}_Calibration_{timestamp}_{lot_id}.csv"
        out_path = os.path.join(calibration_dir, filename)
        self._write_csv(out_path, normal_list)
        return out_path

    def export_intermediate_lot_files(
        self,
        lot_dir: str,
        timestamp: str,
        axis: str,
        id_check_rows: List[Dict],
        processed_data1_rows: List[Dict],
        processed_data2_rows: List[Dict],
        centrifuge_id: str = "Centrifuge1"
    ) -> Dict[str, str]:
        """
        导出 LOT 批次内的中间处理结果文件 (图 1/8 脚本 2、图 5/8):
        - CrashSensor_Centrifuge1_IdCheck_Axis{1/2}_{年月日时分秒}.csv
        - CrashSensor_Centrifuge1_ProcessedData1_Axis{1/2}_{年月日时分秒}.csv
        - CrashSensor_Centrifuge1_ProcessedData2_Axis{1/2}_{年月日时分秒}.csv
        - Lot_Summary_Axis{1/2}.csv
        """
        os.makedirs(lot_dir, exist_ok=True)
        # 清理同一轴向的旧中间文件
        try:
            for f in os.listdir(lot_dir):
                if f.startswith(f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_") or \
                   f.startswith(f"CrashSensor_{centrifuge_id}_ProcessedData1_{axis}_") or \
                   f.startswith(f"CrashSensor_{centrifuge_id}_ProcessedData2_{axis}_"):
                    os.remove(os.path.join(lot_dir, f))
        except Exception:
            pass

        paths = {
            "id_check": os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_{timestamp}.csv"),
            "proc1": os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_ProcessedData1_{axis}_{timestamp}.csv"),
            "proc2": os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_ProcessedData2_{axis}_{timestamp}.csv"),
            "summary": os.path.join(lot_dir, f"Lot_Summary_{axis}.csv"),
        }
        self._write_csv(paths["id_check"], id_check_rows)
        self._write_csv(paths["proc1"], processed_data1_rows)
        self._write_csv(paths["proc2"], processed_data2_rows)
        self._write_csv(paths["summary"], processed_data2_rows)
        return paths

    def export_axis_idcheck_only(
        self,
        lot_dir: str,
        timestamp: str,
        axis: str,
        parsed_slots: Dict[int, Any],
        centrifuge_id: str = "Centrifuge1",
    ) -> str:
        """
        修改16(第2项): 独立 ID Check 导出，仅检查器件 ID 是否存在，不对加速度台阶做检查，不覆盖 ProcessedData1/2。
        """
        os.makedirs(lot_dir, exist_ok=True)
        try:
            for f in os.listdir(lot_dir):
                if f.startswith(f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_"):
                    os.remove(os.path.join(lot_dir, f))
        except Exception:
            pass

        id_check_path = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_{timestamp}.csv")
        id_check_rows = []
        for s in range(24):
            b_id = (s // 6) + 1
            s_id = (s % 6) + 1
            fixture = "N" if b_id in (1, 2) else "P"
            item = (parsed_slots or {}).get(s, {})
            is_valid = bool(item.get("is_valid", False))
            dev_code = item.get("device_code_11") or "000000000000"
            cfg29_val = item.get("cfg29_val") or 0
            cfg28_val = item.get("cfg28_val") or 0
            cfg27_val = item.get("cfg27_val") or 0

            dev_code_16 = item.get("芯片器件码")
            if not dev_code_16:
                if cfg29_val or cfg28_val or cfg27_val:
                    dev_code_16 = f"{cfg29_val:04X}{cfg28_val:04X}{cfg27_val:04X}"
                else:
                    dev_code_16 = dev_code

            status_msg = item.get("status_msg", "")
            if is_valid:
                st_str = "Valid"
            elif status_msg == "空载通道 (无器件)" or not item:
                st_str = "Empty"
            else:
                st_str = f"Error({status_msg})"

            id_check_rows.append({
                "工位": s,
                "供电板编号": b_id,
                "通道编号": s_id,
                "CAN_ID": f"0x1{b_id}{s_id}",
                "通道号_0x25X": f"0x25{chr(64+b_id)}",
                "工装类别": fixture,
                "芯片器件码": dev_code_16 if is_valid else "-",
                "芯片编号_HEX": dev_code_16 if is_valid else "000000000000",
                "完整32位Hex_UID": item.get("uid_32", "-") if is_valid else "-",
                "生产日期_真实日期": item.get("生产日期_真实日期", "-") if is_valid else "-",
                "状态": st_str,
            })
        self._write_csv(id_check_path, id_check_rows)
        return id_check_path

    def export_axis_processed_data1_and_idcheck(
        self,
        lot_dir: str,
        timestamp: str,
        axis: str,
        parsed_slots: Dict[int, Any],
        series_map: Dict[int, List[float]],
        paired_neg_series_map: Optional[Dict[int, List[float]]] = None,
        centrifuge_id: str = "Centrifuge1"
    ) -> Dict[str, str]:
        """
        按照需求 11 规范导出第一次处理后生成的两份关键 CSV 文件:
        (1) 测试数据：CrashSensor_Centrifuge1_ProcessedData1_Axis{1/2}_{年月日时分秒}.csv
        (2) ID检测数据：CrashSensor_Centrifuge1_IdCheck_Axis{1/2}_{年月日时分秒}.csv
        需求 8: 工装类型改用 P/N
        需求 13: 同一 lot 内只保留最新生成的文件
        """
        os.makedirs(lot_dir, exist_ok=True)
        try:
            for f in os.listdir(lot_dir):
                if f.startswith(f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_") or \
                   f.startswith(f"CrashSensor_{centrifuge_id}_ProcessedData1_{axis}_"):
                    os.remove(os.path.join(lot_dir, f))
        except Exception:
            pass

        id_check_path = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_IdCheck_{axis}_{timestamp}.csv")
        proc1_path = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_ProcessedData1_{axis}_{timestamp}.csv")

        # 1. 组装并写入 IdCheck CSV
        id_check_rows = []
        for s in range(24):
            b_id = (s // 6) + 1
            s_id = (s % 6) + 1
            # 需求 8: 25C/25D (板3/4) 为正向 P，25A/25B (板1/2) 为负向 N
            fixture = "N" if b_id in (1, 2) else "P"
            item = parsed_slots.get(s, {})
            is_valid = item.get("is_valid", False)
            dev_code = item.get("device_code_11") or "00000000000"
            cfg29_val = item.get("cfg29_val") or 0
            cfg28_val = item.get("cfg28_val") or 0
            cfg27_val = item.get("cfg27_val") or 0

            dev_code_16 = item.get("芯片器件码")
            if not dev_code_16:
                if cfg29_val or cfg28_val or cfg27_val:
                    dev_code_16 = f"{cfg29_val:04X}{cfg28_val:04X}{cfg27_val:04X}"
                else:
                    dev_code_16 = dev_code

            id_check_rows.append({
                "工位": s,
                "供电板编号": b_id,
                "通道编号": s_id,
                "CAN_ID": f"0x1{b_id}{s_id}",
                "通道号_0x25X": f"0x25{chr(64+b_id)}",
                "工装类别": fixture,
                "芯片器件码": dev_code_16 if is_valid else "-",
                "芯片编号_HEX": dev_code_16 if is_valid else "000000000000",
                "完整32位Hex_UID": item.get("uid_32", "-") if is_valid else "-",
                "生产日期_真实日期": item.get("生产日期_真实日期", "-") if is_valid else "-",
                "状态": "Valid" if is_valid else "Empty/Error",
            })
        self._write_csv(id_check_path, id_check_rows)

        # 2. 组装并写入 ProcessedData1 CSV (时序加速度矩阵)
        cols = []
        col_data = []

        for s in range(24):
            item = parsed_slots.get(s, {})
            if not item.get("is_valid"):
                continue
            dev_code = item.get("芯片器件码") or item.get("device_code_11") or f"Chip{s}"
            pos_series = series_map.get(s, [])
            neg_series = paired_neg_series_map.get(s, []) if paired_neg_series_map else []

            # 正向数据列
            if pos_series:
                cols.append(f"{dev_code}_+160g")
                col_data.append(pos_series)

            # 负向数据列 (若有则添加，若缺失则天然兼容仅保留 +160g)
            if neg_series:
                cols.append(f"{dev_code}_-160g")
                col_data.append(neg_series)

        if cols:
            max_len = max((len(c) for c in col_data), default=0)
            with open(proc1_path, mode="w", newline="", encoding="utf-8-sig") as f_out:
                writer = csv.writer(f_out)
                writer.writerow(cols)
                for r_idx in range(max_len):
                    row_vals = []
                    for c_list in col_data:
                        if r_idx < len(c_list):
                            val = c_list[r_idx]
                            row_vals.append(int(round(val)) if isinstance(val, (int, float)) else val)
                        else:
                            row_vals.append("")
                    writer.writerow(row_vals)
        else:
            with open(proc1_path, mode="w", newline="", encoding="utf-8-sig") as f_out:
                f_out.write("No_Valid_Data\n")

        return {"id_check": id_check_path, "proc1": proc1_path}

    def update_rework_to_normal_closure(
        self,
        rework_csv_path: str,
        normal_csv_path: str,
        resolved_device_codes: List[str],
        resolved_details: List[Dict]
    ):
        """
        良率闭环状态流转:
        当芯片在 Rework_Lot 中复测合格:
        1. 在 Rework_List 中将其状态更新为 Resolved
        2. 追加写入 Normal_List，确保当天结项良率统计精确闭环
        """
        if os.path.exists(rework_csv_path):
            df_rework = pd.read_csv(rework_csv_path, dtype=str)
            if "芯片编号_HEX" in df_rework.columns and "复测状态" in df_rework.columns:
                resolved_strs = [str(x).strip() for x in resolved_device_codes]
                mask = df_rework["芯片编号_HEX"].astype(str).str.strip().isin(resolved_strs)
                df_rework.loc[mask, "复测状态"] = "Resolved"
                self._write_csv(rework_csv_path, df_rework.fillna("").to_dict(orient="records"))

        if resolved_details:
            df_new_normal = pd.DataFrame(resolved_details)
            if os.path.exists(normal_csv_path):
                df_orig = pd.read_csv(normal_csv_path, dtype=str)
                combined = pd.concat([df_orig, df_new_normal], ignore_index=True)
                if "芯片编号_HEX" in combined.columns:
                    combined["_dedup_key"] = combined["芯片编号_HEX"].astype(str).str.strip()
                    combined.drop_duplicates(subset=["_dedup_key"], keep="last", inplace=True)
                    combined.drop(columns=["_dedup_key"], inplace=True)
                self._write_csv(normal_csv_path, combined.fillna("").to_dict(orient="records"))
            else:
                self._write_csv(normal_csv_path, df_new_normal.fillna("").to_dict(orient="records"))

    @staticmethod
    def _format_excel_left_text(val: Any) -> Any:
        """
        修改16 261201-第1项:
        在导出 CSV 时对所有可能被 Excel/WPS 自动识别为数值、科学计数法 (如 420000373584... -> 4.2E+31, 1234E56)
        或日期的单元格统一添加前导制表符 '\\t'：
        1. 彻底杜绝 32 位全数字/含 E 的 Hex_UID 被转为科学计数法截断精度、或前导 0 被吞；
        2. 强制 Excel/WPS 将全表所有数据按文本格式统一居左侧显示；
        3. Python pd.read_csv / .strip() / int() / float() 均可 100% 无损解析。
        """
        if val is None:
            return ""
        s_raw = str(val)
        s_val = s_raw.strip()
        if not s_val or s_val == "-":
            return s_val
        # 避免重复叠加 \t
        if s_raw.startswith("\t"):
            return f"\t{s_val}"
        # 判断是否会被 Excel/WPS 识别为数字、百分比、科学计数法或日期 (这些类型默认右对齐或发生精度截断)
        import re as _re
        is_excel_numeric_or_date = bool(
            _re.fullmatch(r"[+-]?\d+(\.\d+)?%?", s_val)
            or _re.fullmatch(r"[+-]?\d+(\.\d+)?[Ee][+-]?\d+", s_val)
            or _re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}(\s+\d{1,2}:\d{2}(:\d{2})?)?", s_val)
        )
        if is_excel_numeric_or_date:
            return f"\t{s_val}"
        return s_val

    @staticmethod
    def _write_csv(path: str, data: List[Dict]):
        if not data:
            # 写入空表头占位
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("提示\n无记录\n")
            return

        # 修改16 261201-第1项:
        # 1. 强制完整32位Hex_UID/芯片器件码/编号等永不转科学计数法(如 4.2E+31)、永不吞前导0；
        # 2. 对全表所有数值/日期/UID 列统一加 '\t' 文本保护，确保 Excel/WPS 打开时全表数据居左侧显示。
        excel_force_text_cols = {"芯片编号_HEX", "芯片器件码", "16位芯片器件码", "完整32位Hex_UID"}
        keys = list(data[0].keys())
        safe_rows = []
        for row in data:
            new_row = {}
            for k in keys:
                raw_v = row.get(k, "")
                if k in excel_force_text_cols and raw_v is not None:
                    s_val = str(raw_v).strip()
                    if s_val and s_val != "-":
                        # 对 UID/器件码列，只要是纯数字或含 E 科学计数法形态，强制加 \t 保护
                        new_row[k] = ResultConsolidator._format_excel_left_text(s_val)
                    else:
                        new_row[k] = s_val
                else:
                    new_row[k] = ResultConsolidator._format_excel_left_text(raw_v)
            safe_rows.append(new_row)

        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(safe_rows)

    @staticmethod
    def get_daily_yield_file(daily_dir: str, date_str: Optional[str] = None) -> str:
        """获取当日良率断点记录 CSV 路径: {daily_dir}/Daily_Yield_Stats_{YYYYMMDD}.csv (需求 11(2))"""
        if not date_str:
            d_str = datetime.datetime.now().strftime("%Y%m%d")
        else:
            d_str = date_str.replace("-", "").replace("_", "")
        return os.path.join(daily_dir, f"Daily_Yield_Stats_{d_str}.csv")

    def load_daily_yield(self, daily_dir: str, date_str: Optional[str] = None) -> Dict[str, Any]:
        """从当日断点 CSV 加载历史累计 Pass/Fail 数据，按批次LOT去重汇总(保留各LOT最新一次合流标定结果)"""
        csv_file = self.get_daily_yield_file(daily_dir, date_str)
        if not os.path.exists(csv_file):
            return {"total_pass": 0, "total_fail": 0, "yield_rate": 0.0, "batches": 0, "file_path": csv_file}
        try:
            df = pd.read_csv(csv_file)
            if not df.empty:
                if "本批Pass" in df.columns and "本批Fail" in df.columns:
                    df_work = df.copy()
                    if "批次LOT" in df_work.columns:
                        lot_series = df_work["批次LOT"].fillna("").astype(str).str.strip()
                        # 空 LOT 保持各自独立行，有名 LOT 按最新一次合流标定结果去重覆盖
                        lot_keys = [
                            lk if lk else f"__ROW_{idx}"
                            for idx, lk in enumerate(lot_series.tolist())
                        ]
                        df_work["_lot_key"] = lot_keys
                        df_work = df_work.drop_duplicates(subset=["_lot_key"], keep="last")
                    p_series = pd.to_numeric(df_work["本批Pass"], errors="coerce").fillna(0).astype(int)
                    f_series = pd.to_numeric(df_work["本批Fail"], errors="coerce").fillna(0).astype(int)
                    valid_mask = (p_series + f_series) > 0
                    p = int(p_series[valid_mask].sum())
                    fl = int(f_series[valid_mask].sum())
                    batches = int(valid_mask.sum())
                else:
                    last_row = df.iloc[-1]
                    p = int(last_row.get("累计Pass", 0))
                    fl = int(last_row.get("累计Fail", 0))
                    batches = len(df)
                tot = p + fl
                yr = (p / tot * 100.0) if tot > 0 else 0.0
                return {
                    "total_pass": p,
                    "total_fail": fl,
                    "yield_rate": yr,
                    "batches": batches,
                    "file_path": csv_file,
                }
        except Exception:
            pass
        return {"total_pass": 0, "total_fail": 0, "yield_rate": 0.0, "batches": 0, "file_path": csv_file}

    def record_batch_yield(
        self,
        daily_dir: str,
        lot_id: str,
        batch_pass: int,
        batch_fail: int,
        date_str: Optional[str] = None
    ) -> Dict[str, Any]:
        """记录单批次双轴合流标定后的良率，按批次LOT幂等更新(同LOT重跑覆盖不重复累加)并重算累计Pass/Fail"""
        csv_file = self.get_daily_yield_file(daily_dir, date_str)
        now_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lot_key = str(lot_id or "").strip() or "LOT1"
        bp = max(0, int(batch_pass))
        bf = max(0, int(batch_fail))

        rows: List[Dict[str, Any]] = []
        if os.path.exists(csv_file):
            try:
                df_old = pd.read_csv(csv_file)
                if not df_old.empty and "本批Pass" in df_old.columns and "本批Fail" in df_old.columns:
                    # 保留已有批次，按 LOT 去重且自动跳过当前同 LOT 旧记录(将用本次最新结果替换)
                    seen_lots: Dict[str, int] = {}
                    for _, r in df_old.iterrows():
                        r_lot = str(r.get("批次LOT", "")).strip() if pd.notna(r.get("批次LOT", "")) else ""
                        r_p = int(pd.to_numeric(r.get("本批Pass", 0), errors="coerce") or 0)
                        r_f = int(pd.to_numeric(r.get("本批Fail", 0), errors="coerce") or 0)
                        if (r_p + r_f) <= 0:
                            continue
                        if r_lot == lot_key:
                            continue
                        entry = {
                            "记录时间": str(r.get("记录时间", now_time)),
                            "批次LOT": r_lot,
                            "本批Pass": r_p,
                            "本批Fail": r_f,
                        }
                        if r_lot and r_lot in seen_lots:
                            rows[seen_lots[r_lot]] = entry
                        else:
                            if r_lot:
                                seen_lots[r_lot] = len(rows)
                            rows.append(entry)
            except Exception:
                rows = []

        if (bp + bf) > 0:
            rows.append({
                "记录时间": now_time,
                "批次LOT": lot_key,
                "本批Pass": bp,
                "本批Fail": bf,
            })

        # 自顶向下严格重算累计 Pass / Fail 与良率
        cum_p = 0
        cum_f = 0
        out_rows: List[Dict[str, Any]] = []
        for entry in rows:
            cum_p += int(entry["本批Pass"])
            cum_f += int(entry["本批Fail"])
            tot = cum_p + cum_f
            yr = (cum_p / tot * 100.0) if tot > 0 else 0.0
            out_rows.append({
                "记录时间": entry["记录时间"],
                "批次LOT": entry["批次LOT"],
                "本批Pass": int(entry["本批Pass"]),
                "本批Fail": int(entry["本批Fail"]),
                "累计Pass": cum_p,
                "累计Fail": cum_f,
                "当日综合良率": f"{yr:.1f}%",
            })

        os.makedirs(daily_dir, exist_ok=True)
        cols = ["记录时间", "批次LOT", "本批Pass", "本批Fail", "累计Pass", "累计Fail", "当日综合良率"]
        pd.DataFrame(out_rows, columns=cols).to_csv(csv_file, mode="w", header=True, index=False, encoding="utf-8-sig")

        final_tot = cum_p + cum_f
        final_yr = (cum_p / final_tot * 100.0) if final_tot > 0 else 0.0
        return {
            "total_pass": cum_p,
            "total_fail": cum_f,
            "yield_rate": final_yr,
            "batches": len(out_rows),
            "file_path": csv_file,
        }

    # =========================================================================
    # 修改18-第2项: 按芯片编号唯一索引的全局 Pass/Fail 总表 (Chip_Yield_Master.csv)
    # 避免首次测试 Fail、复测 Pass 仍被重复计数；复测自动核对总表并更新为最新日期测试结果
    # =========================================================================
    def get_chip_yield_master_file(self, centrifuge_id: str = "Centrifuge1") -> str:
        """获取按芯片编号去重的 Pass/Fail 总表路径"""
        cons_dir = os.path.join(self.base_output_dir, centrifuge_id, "Data_Consolidation")
        os.makedirs(cons_dir, exist_ok=True)
        return os.path.join(cons_dir, "Chip_Yield_Master.csv")

    @staticmethod
    def _normalize_date_ymd(date_str: Optional[str]) -> str:
        """统一格式化日期为 YYYY-MM-DD，便于总表当日/历史精确匹配"""
        s = str(date_str or "").strip().replace("/", "-")
        m = re.match(r"^(\d{4})-?(\d{1,2})-?(\d{1,2})$", s)
        if m:
            return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        return datetime.datetime.now().strftime("%Y-%m-%d")

    def _read_chip_yield_master_rows(self, master_file: str) -> Dict[str, Dict[str, Any]]:
        """读取全局 Pass/Fail 总表，返回 {12位芯片编号: row_dict}"""
        records: Dict[str, Dict[str, Any]] = {}
        if not os.path.exists(master_file):
            return records
        try:
            df = self._read_processed_data2_dataframe(master_file)
            if df is None or df.empty or "芯片编号_HEX" not in df.columns:
                return records
            for _, r in df.iterrows():
                code = self.normalize_device_code_12(r.get("芯片编号_HEX", ""))
                if not code or set(code) == {"0"} or code == "-":
                    continue
                st_raw = str(r.get("最新状态", "")).strip().lower()
                status = "Pass" if st_raw in ("pass", "passed", "ok", "normal") else "Fail"
                try:
                    cnt = int(float(str(r.get("测试次数", 1)).strip() or 1))
                except Exception:
                    cnt = 1
                records[code] = {
                    "芯片编号_HEX": code,
                    "最新状态": status,
                    "最新测试日期": self._normalize_date_ymd(r.get("最新测试日期", "")),
                    "最新批次LOT": str(r.get("最新批次LOT", "")).strip(),
                    "首次测试日期": self._normalize_date_ymd(r.get("首次测试日期", r.get("最新测试日期", ""))),
                    "测试次数": max(1, cnt),
                    "异常原因": str(r.get("异常原因", "-")).strip() or "-",
                    "更新时间": str(r.get("更新时间", "")).strip(),
                }
        except Exception:
            pass
        return records

    def upsert_chip_yield_records(
        self,
        chip_records: List[Dict[str, Any]],
        date_str: Optional[str] = None,
        lot_id: str = "",
        centrifuge_id: str = "Centrifuge1",
    ) -> Dict[str, Any]:
        """
        修改18-第2项: 按芯片编号更新全局 Pass/Fail 总表:
        - chip_records 每项包含: {"chip_code": "000035810005", "status": "Pass"/"Fail", "reason": "..."}
        - 若芯片已存在于总表 (如历史 Fail，本次复测 Pass): 直接覆盖更新为最新状态与最新测试日期，测试次数 +1，绝不重复计数；
        - 若为新芯片: 追加写入总表。
        """
        master_file = self.get_chip_yield_master_file(centrifuge_id=centrifuge_id)
        records = self._read_chip_yield_master_rows(master_file)
        norm_date = self._normalize_date_ymd(date_str)
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lot_clean = str(lot_id or "").strip()

        updated_cnt = 0
        for item in chip_records or []:
            raw_code = item.get("chip_code") or item.get("芯片编号_HEX") or ""
            code = self.normalize_device_code_12(raw_code)
            if not code or set(code) == {"0"} or code == "-" or code.startswith("CH_"):
                continue
            st_raw = str(item.get("status") or item.get("最新状态") or "").strip().lower()
            status = "Pass" if st_raw in ("pass", "passed", "ok", "normal") else "Fail"
            reason = str(item.get("reason") or item.get("异常原因") or ("-" if status == "Pass" else "Fail")).strip() or "-"

            if code in records:
                prev = records[code]
                records[code] = {
                    "芯片编号_HEX": code,
                    "最新状态": status,
                    "最新测试日期": norm_date,
                    "最新批次LOT": lot_clean or prev.get("最新批次LOT", ""),
                    "首次测试日期": prev.get("首次测试日期") or norm_date,
                    "测试次数": int(prev.get("测试次数", 1)) + 1,
                    "异常原因": "-" if status == "Pass" else reason,
                    "更新时间": now_str,
                }
            else:
                records[code] = {
                    "芯片编号_HEX": code,
                    "最新状态": status,
                    "最新测试日期": norm_date,
                    "最新批次LOT": lot_clean,
                    "首次测试日期": norm_date,
                    "测试次数": 1,
                    "异常原因": "-" if status == "Pass" else reason,
                    "更新时间": now_str,
                }
            updated_cnt += 1

        if updated_cnt > 0:
            self._write_csv(master_file, list(records.values()))

        return self.load_chip_yield_stats(date_str=norm_date, centrifuge_id=centrifuge_id)

    def load_chip_yield_stats(
        self,
        date_str: Optional[str] = None,
        centrifuge_id: str = "Centrifuge1",
    ) -> Dict[str, Any]:
        """
        从按芯片编号去重的全局总表统计当日与全部唯一芯片的 Pass / Fail 数量。
        """
        master_file = self.get_chip_yield_master_file(centrifuge_id=centrifuge_id)
        norm_date = self._normalize_date_ymd(date_str)
        if not os.path.exists(master_file):
            return {
                "has_master": False,
                "today_pass": 0,
                "today_fail": 0,
                "today_yield_rate": 0.0,
                "all_pass": 0,
                "all_fail": 0,
                "all_yield_rate": 0.0,
                "file_path": master_file,
            }

        records = self._read_chip_yield_master_rows(master_file)
        t_pass = sum(1 for r in records.values() if r["最新测试日期"] == norm_date and r["最新状态"] == "Pass")
        t_fail = sum(1 for r in records.values() if r["最新测试日期"] == norm_date and r["最新状态"] == "Fail")
        a_pass = sum(1 for r in records.values() if r["最新状态"] == "Pass")
        a_fail = sum(1 for r in records.values() if r["最新状态"] == "Fail")

        t_tot = t_pass + t_fail
        a_tot = a_pass + a_fail
        return {
            "has_master": True,
            "today_pass": t_pass,
            "today_fail": t_fail,
            "today_yield_rate": (t_pass / t_tot * 100.0) if t_tot > 0 else 0.0,
            "all_pass": a_pass,
            "all_fail": a_fail,
            "all_yield_rate": (a_pass / a_tot * 100.0) if a_tot > 0 else 0.0,
            "file_path": master_file,
        }

    # =========================================================================
    # LOT 批次号持久化缓存与断点自动恢复判定 (避免重启程序后重置回 LOT1)
    # =========================================================================
    def get_lot_cache_path(self) -> str:
        return os.path.join(self.base_output_dir, ".lot_cache.json")

    @staticmethod
    def _extract_lot_number(val: Any) -> Optional[int]:
        s = str(val or "").strip()
        m = re.search(r"(\d+)", s)
        if not m:
            return None
        try:
            num = int(m.group(1))
            return num if num >= 1 else None
        except Exception:
            return None

    def load_cached_lot(self, date_str: Optional[str] = None) -> int:
        """
        综合当日 LOT 缓存文件 (.lot_cache.json)、当日双轴合流良率表 (Daily_Yield_Stats)
        与当日已有非空 LOT 文件夹判定重启后的正确 LOT 号：
        - 新的一天无记录 -> 返回 1
        - 同日已有缓存值 -> 保留缓存值
        - 同日已有已合流完成的 LOTk (Daily_Yield_Stats) -> 至少推进至 k + 1 (避免覆盖已完成批次)
        - 同日已有进行中的非空 LOTm 文件夹 (尚未合流) -> 至少保留 m (便于断点续测)
        """
        if not date_str:
            date_key = datetime.datetime.now().strftime("%Y-%m-%d")
        else:
            clean = str(date_str).strip().replace("/", "-").replace("_", "-")
            if len(clean) == 8 and clean.isdigit():
                date_key = f"{clean[:4]}-{clean[4:6]}-{clean[6:8]}"
            else:
                date_key = clean

        cached_lot = 1
        cache_path = self.get_lot_cache_path()
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                dates_map = payload.get("dates", {}) if isinstance(payload, dict) else {}
                if isinstance(dates_map, dict) and date_key in dates_map:
                    num = self._extract_lot_number(dates_map.get(date_key))
                    if num:
                        cached_lot = num
            except Exception:
                pass

        # 检查当日 Daily_Yield_Stats 中已合流完成的批次号 (已完成 LOTk -> 下次至少 k+1)
        completed_next_lot = 1
        disk_max_lot = 1
        try:
            parts = date_key.split("-")
            if len(parts) == 3:
                y, m, d = parts[0], parts[1].zfill(2), parts[2].zfill(2)
                d_compact = f"{y}{m}{d}"
                c1_daily = os.path.join(self.base_output_dir, "Centrifuge1", "Data_Consolidation", y, m, d)
                yield_csv = os.path.join(c1_daily, f"Daily_Yield_Stats_{d_compact}.csv")
                if os.path.exists(yield_csv):
                    try:
                        df_y = pd.read_csv(yield_csv)
                        if not df_y.empty and "批次LOT" in df_y.columns:
                            max_done = 0
                            for raw_lot in df_y["批次LOT"].dropna().tolist():
                                num = self._extract_lot_number(raw_lot)
                                if num and num > max_done:
                                    max_done = num
                            if max_done >= 1:
                                completed_next_lot = max_done + 1
                    except Exception:
                        pass

                # 扫描当日非空 Normal_Lot/LOT* 目录 (仅统计包含实际文件的目录)
                for cent in ("Centrifuge1", "Centrifuge2"):
                    nl_root = os.path.join(self.base_output_dir, cent, "Data_Consolidation", y, m, d, "Normal_Lot")
                    if os.path.isdir(nl_root):
                        for entry in os.listdir(nl_root):
                            if not entry.upper().startswith("LOT"):
                                continue
                            full_lot_dir = os.path.join(nl_root, entry)
                            if not os.path.isdir(full_lot_dir):
                                continue
                            num = self._extract_lot_number(entry)
                            if not num:
                                continue
                            has_any_file = False
                            for _, _, fns in os.walk(full_lot_dir):
                                if fns:
                                    has_any_file = True
                                    break
                            if has_any_file and num > disk_max_lot:
                                disk_max_lot = num
        except Exception:
            pass

        return max(1, cached_lot, completed_next_lot, disk_max_lot)

    def save_cached_lot(self, lot_val: Any, date_str: Optional[str] = None) -> int:
        """持久化当前日期对应的 LOT 批次号至 .lot_cache.json"""
        if not date_str:
            date_key = datetime.datetime.now().strftime("%Y-%m-%d")
        else:
            clean = str(date_str).strip().replace("/", "-").replace("_", "-")
            if len(clean) == 8 and clean.isdigit():
                date_key = f"{clean[:4]}-{clean[4:6]}-{clean[6:8]}"
            else:
                date_key = clean

        lot_num = self._extract_lot_number(lot_val) or 1
        cache_path = self.get_lot_cache_path()
        payload: Dict[str, Any] = {"dates": {}}
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    old = json.load(f)
                if isinstance(old, dict) and isinstance(old.get("dates"), dict):
                    payload["dates"] = dict(old["dates"])
            except Exception:
                payload = {"dates": {}}

        payload["dates"][date_key] = lot_num
        # 最多保留最近 90 天缓存，避免文件无限增长
        if len(payload["dates"]) > 90:
            for old_k in sorted(payload["dates"].keys())[:-90]:
                payload["dates"].pop(old_k, None)
        payload["last_date"] = date_key
        payload["last_lot"] = lot_num
        payload["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        try:
            os.makedirs(os.path.dirname(cache_path), exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        return lot_num

    @staticmethod
    def pair_dual_axis_slots(
        ax1_slots: Optional[Dict[int, Dict[str, Any]]],
        ax2_slots: Optional[Dict[int, Dict[str, Any]]],
        series1: Dict[int, List[float]],
        series2: Dict[int, List[float]],
        lot_id: str = "LOT1",
    ) -> List[Dict[str, Any]]:
        """
        智能双轴 (Axis1 + Axis2) 合流配对引擎:
        1. 同槽位优先配对；若同一颗芯片 (11位器件码有效且唯一) 在工装翻转/重插后出现在 Axis2 的其他槽位，
           自动按器件码跨槽位精准合流，避免误判为两颗缺轴芯片。
        2. 兼容纯 0x25X 实测数据 (当采集时序错过上电瞬间 0x1XX 器件码帧，但 0x25A~0x25D 动态加速度数据完整时)，
           自动保留通道并分配回退标识 CH_B{b}S{s}，严禁静默丢弃全部有效波形。
        """
        ax1_slots = ax1_slots or {}
        ax2_slots = ax2_slots or {}
        series1 = series1 or {}
        series2 = series2 or {}

        # 为 Axis2 中拥有有效且唯一 11 位器件码的工位建立反查表
        ax2_code_to_slots: Dict[str, List[int]] = {}
        for s2, it2 in ax2_slots.items():
            if it2 and it2.get("is_valid"):
                c2 = str(it2.get("device_code_11", "")).strip()
                if c2 and c2 != "00000000000":
                    ax2_code_to_slots.setdefault(c2, []).append(s2)

        consumed_ax2_slots = set()
        paired_records: List[Dict[str, Any]] = []

        def _is_explicit_empty(item: Dict[str, Any]) -> bool:
            return bool(item) and item.get("status_msg") == "空载通道 (无器件)"

        def _is_broken(item: Dict[str, Any]) -> bool:
            return bool(item) and (not item.get("is_valid", False)) and item.get("status_msg") != "空载通道 (无器件)"

        # 第一遍：遍历 Axis1 的 24 个物理槽位并与 Axis2 配对
        for s in range(24):
            b_id = (s // 6) + 1
            s_id = (s % 6) + 1
            fixture = "N" if b_id in (1, 2) else "P"

            item1 = ax1_slots.get(s, {})
            ser1 = series1.get(s, []) or []

            # 选择对应的 Axis2 槽位
            s2_match = s
            item2 = ax2_slots.get(s, {})
            c1 = str(item1.get("device_code_11", "")).strip() if (item1 and item1.get("is_valid")) else ""
            c2_same = str(item2.get("device_code_11", "")).strip() if (item2 and item2.get("is_valid")) else ""

            if c1 and c1 != "00000000000":
                if c2_same != c1 and c1 in ax2_code_to_slots:
                    # 跨槽位按器件码匹配
                    candidates = [cand for cand in ax2_code_to_slots[c1] if cand not in consumed_ax2_slots]
                    if candidates:
                        s2_match = candidates[0]
                        item2 = ax2_slots.get(s2_match, {})

            if s2_match in consumed_ax2_slots:
                item2 = {}
                ser2 = []
            else:
                ser2 = series2.get(s2_match, []) or []

            has_ser1 = len(ser1) > 0
            has_ser2 = len(ser2) > 0

            # 判定是否双轴完全空载 (无有效 ID 帧且无任何动态加速度波形)
            empty1 = (_is_explicit_empty(item1) or not item1) and (not has_ser1)
            empty2 = (_is_explicit_empty(item2) or not item2) and (not has_ser2)
            if empty1 and empty2:
                continue

            # 标记已消费的 Axis2 槽位
            if item2 or has_ser2:
                consumed_ax2_slots.add(s2_match)

            broken1 = _is_broken(item1)
            broken2 = _is_broken(item2)

            fallback_code = f"CH_B{b_id}S{s_id}"
            dev_code = (
                (item1.get("device_code_11") if item1.get("is_valid") else None)
                or (item2.get("device_code_11") if item2.get("is_valid") else None)
                or (fallback_code if (has_ser1 or has_ser2) else "00000000000")
            )
            chip_display = (
                (item1.get("芯片器件码") if item1.get("is_valid") else None)
                or (item2.get("芯片器件码") if item2.get("is_valid") else None)
                or dev_code
            )
            uid = (
                (item1.get("uid_32") if item1.get("is_valid") else None)
                or (item2.get("uid_32") if item2.get("is_valid") else None)
                or "-"
            )

            missing_id_frame = (not item1.get("is_valid")) and (not item2.get("is_valid")) and (has_ser1 or has_ser2)
            is_valid = (not broken1) and (not broken2)
            status_msg = (
                item1.get("status_msg", "通信故障") if broken1 else
                (item2.get("status_msg", "通信故障") if broken2 else
                 ("正常(无0x1XX帧,按通道号配对)" if missing_id_frame else "正常"))
            )

            paired_records.append({
                "slot_index": s,
                "axis2_slot_index": s2_match,
                "board_id": b_id,
                "sensor_id": s_id,
                "can_id": f"0x1{b_id}{s_id}",
                "fixture_type": fixture,
                "device_code_11": dev_code,
                "chip_display": chip_display,
                "uid_32": uid,
                "lot_id": lot_id,
                "is_valid": is_valid,
                "status_msg": status_msg,
                "missing_id_frame": missing_id_frame,
                "has_axis1_id": bool(item1 and item1.get("is_valid")),
                "has_axis2_id": bool(item2 and item2.get("is_valid")),
                "series_axis1": ser1,
                "series_axis2": ser2,
            })

        # 第二遍：补充仅在 Axis2 中出现且未被消费的槽位 (例如 Axis1 中跨槽位被其他器件占用)
        for s2 in range(24):
            if s2 in consumed_ax2_slots:
                continue
            item2 = ax2_slots.get(s2, {})
            ser2 = series2.get(s2, []) or []
            if (_is_explicit_empty(item2) or not item2) and not ser2:
                continue
            b_id = (s2 // 6) + 1
            s_id = (s2 % 6) + 1
            fixture = "N" if b_id in (1, 2) else "P"
            broken2 = _is_broken(item2)
            fallback_code = f"CH_B{b_id}S{s_id}"
            dev_code = (item2.get("device_code_11") if item2.get("is_valid") else None) or (fallback_code if ser2 else "00000000000")
            chip_display = (item2.get("芯片器件码") if item2.get("is_valid") else None) or dev_code
            uid = (item2.get("uid_32") if item2.get("is_valid") else None) or "-"
            paired_records.append({
                "slot_index": s2,
                "axis2_slot_index": s2,
                "board_id": b_id,
                "sensor_id": s_id,
                "can_id": f"0x1{b_id}{s_id}",
                "fixture_type": fixture,
                "device_code_11": dev_code,
                "chip_display": chip_display,
                "uid_32": uid,
                "lot_id": lot_id,
                "is_valid": not broken2,
                "status_msg": item2.get("status_msg", "通信故障") if broken2 else "正常(仅Axis2)",
                "missing_id_frame": (not item2.get("is_valid")) and bool(ser2),
                "has_axis1_id": False,
                "has_axis2_id": bool(item2 and item2.get("is_valid")),
                "series_axis1": [],
                "series_axis2": ser2,
            })

        return paired_records

    def export_axis_process_artifacts(
        self,
        lot_dir: str,
        timestamp: str,
        axis: str,
        parsed_slots: Dict[int, Any],
        series_map: Dict[int, List[float]],
        cent_processor: Any,
        centrifuge_id: str = "Centrifuge1",
        generate_plots: bool = True,
        step_only_pass: bool = True,
        peak_abs_range: Optional[Tuple[float, float]] = None,
    ) -> Dict[str, Any]:
        """
        导出单轴解析的过程文件：
        1. CrashSensor_{cent}_ProcessedData2_{axis}_{ts}.csv (各通道多台阶自适应解析汇总表)
        2. Process_Files/{axis}/{chip}_{axis}_Waveform.png (纵坐标=码值 LSB，横坐标=点的个数，含台阶标注)
        说明:
        - Centrifuge1 单轴解析支持严格台阶数门禁 + 峰值平台均值_LSB 范围校验 (peak_abs_range=(80, 130))；
        - Centrifuge2 单轴解析默认 step_only_pass=True、peak_abs_range=None (有台阶即 Pass)。
        """
        os.makedirs(lot_dir, exist_ok=True)
        try:
            for f in os.listdir(lot_dir):
                if f.startswith(f"CrashSensor_{centrifuge_id}_ProcessedData2_{axis}_"):
                    os.remove(os.path.join(lot_dir, f))
        except Exception:
            pass

        fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
        analysis_map = cent_processor.analyze_slot_plateaus(series_map, axis, fixture_map)

        proc2_rows = []
        plot_files = []
        plot_dir = os.path.join(lot_dir, "Process_Files", axis)
        if generate_plots:
            os.makedirs(plot_dir, exist_ok=True)

        for s in range(24):
            b_id = (s // 6) + 1
            s_id = (s % 6) + 1
            fixture = fixture_map[s]
            item = (parsed_slots or {}).get(s, {})
            ser = (series_map or {}).get(s, []) or []
            if not item.get("is_valid") and not ser:
                continue

            dev_code = (
                (item.get("芯片器件码") or item.get("device_code_11"))
                if item.get("is_valid")
                else None
            ) or f"CH_B{b_id}S{s_id}"
            info = analysis_map.get(s, {})
            pres = info.get("plateau_res", {})
            peak_m = info.get("peak_mean")
            is_fault = bool(info.get("is_fault", False))
            diag_reasons = list(info.get("fault_reasons", []))
            diag_str = "; ".join(diag_reasons) if diag_reasons else "-"
            nz = pres.get("nonzero_plateaus", [])
            step_str = " | ".join([f"{p['mean']:.2f}({p['count']}点)" for p in nz]) if nz else "-"

            has_step = (len(nz) >= 1) and (peak_m is not None)
            fail_reasons: List[str] = []
            if not ser and not has_step:
                status_str = "NoData"
                err_reason = "无波形数据"
                single_pass = False
                plot_fail_tag = "无波形数据"
            else:
                if not has_step:
                    fail_reasons.append("未检测到有效加速度台阶")
                elif (not step_only_pass) and is_fault:
                    fail_reasons.extend(diag_reasons or ["台阶异常/跳变"])
                if has_step and peak_abs_range is not None:
                    p_min, p_max = float(peak_abs_range[0]), float(peak_abs_range[1])
                    if abs(float(peak_m)) < p_min or abs(float(peak_m)) > p_max:
                        fail_reasons.append(f"峰值平台均值超限(|{peak_m:.2f}|不在[{p_min:g},{p_max:g}] LSB)")

                single_pass = len(fail_reasons) == 0
                status_str = "Passed" if single_pass else "Fail"
                err_reason = "-" if single_pass else "; ".join(fail_reasons)
                plot_fail_tag = None if single_pass else ("; ".join(fail_reasons))

            if s in analysis_map:
                analysis_map[s]["has_step"] = has_step
                analysis_map[s]["single_axis_pass"] = single_pass
                analysis_map[s]["single_axis_fail_reason"] = err_reason

            proc2_rows.append({
                "工位": s,
                "供电板编号": b_id,
                "通道编号": s_id,
                "CAN_ID": f"0x1{b_id}{s_id}",
                "工装类别": fixture,
                "芯片器件码": dev_code,
                "芯片编号_HEX": dev_code,
                "完整32位Hex_UID": item.get("uid_32", "-") if item.get("is_valid") else "-",
                "采样点数": len(ser),
                "忽略错误码点数": pres.get("error_code_count", 0),
                "最大跳变Span_LSB": f"{pres.get('max_valid_jump', 0.0):.1f}",
                "检测到台阶数": len(nz),
                "0g基线均值_LSB": f"{pres['mean_0']:.2f}" if pres.get("mean_0") is not None else "-",
                "各台阶稳态均值_LSB": step_str,
                "峰值平台均值_LSB": f"{peak_m:.2f}" if peak_m is not None else "-",
                "状态": status_str,
                "异常原因": err_reason,
                "波形诊断备注": diag_str,
            })

            if generate_plots and len(ser) > 0:
                safe_name = str(dev_code).replace("/", "_").replace("\\", "_")
                p_path = os.path.join(plot_dir, f"{safe_name}_B{b_id}S{s_id}_{axis}_Waveform.png")
                cent_processor.create_waveform_with_plateaus_plot(
                    series=ser,
                    plateau_res=pres,
                    title=f"{centrifuge_id} {axis} | B{b_id}-S{s_id} ({dev_code}) | 识别台阶数: {len(nz)}",
                    output_path=p_path,
                    step_only_pass=step_only_pass,
                    fail_tag=plot_fail_tag,
                )
                plot_files.append(p_path)

        proc2_path = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_ProcessedData2_{axis}_{timestamp}.csv")
        self._write_csv(proc2_path, proc2_rows)

        return {
            "proc2": proc2_path,
            "plot_dir": plot_dir,
            "plot_files": plot_files,
            "analysis_map": analysis_map,
        }

    def export_dual_axis_process_artifacts(
        self,
        lot_dir: str,
        timestamp: str,
        lot_id: str,
        paired_records: List[Dict[str, Any]],
        cent_processor: Any,
        centrifuge_id: str = "Centrifuge1",
        custom_accel_seq: Optional[List[float]] = None,
        fixed_step_g: Optional[float] = None,
        cal_lookup: Optional[Dict[str, Dict[str, Any]]] = None,
        generate_plots: bool = True,
    ) -> Dict[str, Any]:
        """
        双轴合流完整过程文件导出引擎 (补充合并后的过程 CSV 与过程图):
        1. CrashSensor_{cent}_Merged_RawData_{ts}_{lot}.csv
           -> 每个芯片 Axis1+Axis2 顺序合并的完整码值时序 (行索引=点的个数，列值=码值 LSB)
        2. CrashSensor_{cent}_Merged_StaircaseData_{ts}_{lot}.csv
           -> 每个芯片双轴提取的稳态台阶按码值升序合并后的阶梯数据 (复现 _between_edges_processed_merge.csv)
        3. CrashSensor_{cent}_ProcessedData2_DualAxis_Summary_{ts}_{lot}.csv
           -> 双轴合流台阶明细汇总表 (含 Axis1/Axis2 点数、台阶数、全部台阶均值、峰值、零偏、斜率、非线性度、Span/ADJ)
        4. Process_Files/DualAxis_Merged/{chip}_DualAxis_Merged_Waveform.png
           -> 双轴合并原始波形过程图 (纵坐标=码值 LSB，横坐标=点的个数)
        5. Process_Files/DualAxis_Merged/{chip}_DualAxis_Merged_Staircase.png
           -> 双轴合并稳态阶梯过程图 (纵坐标=码值 LSB，横坐标=点的个数)
        6. Process_Files/DualAxis_Merged/{chip}_Nonlinearity_Fitting.png & .csv (若满足线性拟合条件)
        7. Process_Files/All_Channels_DualAxis_Overview_{ts}.png
           -> 全通道双轴合流总览图 (纵坐标=码值 LSB，横坐标=点的个数)
        """
        import numpy as np
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        os.makedirs(lot_dir, exist_ok=True)
        # 清理旧时间戳的合流过程文件，保持目录整洁
        prefixes_to_clean = (
            f"CrashSensor_{centrifuge_id}_Merged_RawData_",
            f"CrashSensor_{centrifuge_id}_Merged_StaircaseData_",
            f"CrashSensor_{centrifuge_id}_ProcessedData2_DualAxis_Summary_",
        )
        try:
            for f in os.listdir(lot_dir):
                if f.endswith(".csv") and f.startswith(prefixes_to_clean) and f.endswith(f"_{lot_id}.csv"):
                    os.remove(os.path.join(lot_dir, f))
        except Exception:
            pass

        process_root = os.path.join(lot_dir, "Process_Files")
        merged_plot_dir = os.path.join(process_root, "DualAxis_Merged")
        os.makedirs(merged_plot_dir, exist_ok=True)

        merged_raw_cols: Dict[str, np.ndarray] = {}
        merged_stair_cols: Dict[str, np.ndarray] = {}
        summary_rows: List[Dict[str, Any]] = []
        channel_merged_map: Dict[int, Dict[str, Any]] = {}
        plot_files: List[str] = []
        overview_entries: List[Tuple[str, np.ndarray, np.ndarray]] = []

        for rec in paired_records:
            s = rec["slot_index"]
            b_id = rec["board_id"]
            s_id = rec["sensor_id"]
            dev_code = rec["device_code_11"]
            fixture = rec["fixture_type"]
            ser1 = rec.get("series_axis1") or []
            ser2 = rec.get("series_axis2") or []

            merged_info = cent_processor.merge_dual_axis_channel(
                series_axis1=ser1,
                series_axis2=ser2,
                custom_accel_seq=custom_accel_seq,
                fixed_step_g=fixed_step_g,
            )
            channel_merged_map[s] = merged_info

            col_key = f"{dev_code}_B{b_id}S{s_id}"
            if len(merged_info["merged_raw"]) > 0:
                merged_raw_cols[col_key] = merged_info["merged_raw"]
                overview_entries.append((f"B{b_id}S{s_id}({str(dev_code)[-6:]})", np.asarray(ser1, dtype=float), np.asarray(ser2, dtype=float)))
            if len(merged_info["merged_staircase"]) > 0:
                merged_stair_cols[col_key] = merged_info["merged_staircase"]

            p1_nz = merged_info["p1_res"].get("nonzero_plateaus", [])
            p2_nz = merged_info["p2_res"].get("nonzero_plateaus", [])
            ax1_steps_str = " | ".join([f"{p['mean']:.2f}" for p in p1_nz]) if p1_nz else "-"
            ax2_steps_str = " | ".join([f"{p['mean']:.2f}" for p in p2_nz]) if p2_nz else "-"
            all_steps_str = " | ".join([f"{m:.2f}" for m in merged_info["merged_step_means"]]) if merged_info["merged_step_means"] else "-"

            # 提取单轴峰值用于展示
            ax1_peak = rec.get("Axis1_Mean")
            ax2_peak = rec.get("Axis2_Mean")
            cal_info = (cal_lookup or {}).get(str(dev_code), {})
            fit_res = merged_info.get("fit_result")

            summary_rows.append({
                "工位": s,
                "供电板编号": b_id,
                "通道编号": s_id,
                "CAN_ID": rec["can_id"],
                "工装类别": fixture,
                "芯片编号_HEX": dev_code,
                "完整32位Hex_UID": rec["uid_32"],
                "Axis1_点数": merged_info["axis1_len"],
                "Axis2_点数": merged_info["axis2_len"],
                "合并总点数": merged_info["axis1_len"] + merged_info["axis2_len"],
                "忽略错误码点数": merged_info["p1_res"].get("error_code_count", 0) + merged_info["p2_res"].get("error_code_count", 0),
                "最大跳变Span_LSB": f"{max(merged_info['p1_res'].get('max_valid_jump', 0.0), merged_info['p2_res'].get('max_valid_jump', 0.0)):.1f}",
                "Axis1_台阶数": len(p1_nz),
                "Axis2_台阶数": len(p2_nz),
                "零偏均值_LSB": f"{merged_info['zero_bias_lsb']:.2f}" if merged_info["zero_bias_lsb"] is not None else "-",
                "Axis1_各台阶均值_LSB": ax1_steps_str,
                "Axis2_各台阶均值_LSB": ax2_steps_str,
                "双轴合并台阶序列_LSB": all_steps_str,
                "Axis1_峰值均值_LSB": f"{ax1_peak:.2f}" if ax1_peak is not None else "-",
                "Axis2_峰值均值_LSB": f"{ax2_peak:.2f}" if ax2_peak is not None else "-",
                "拟合灵敏度_LSB_per_g": f"{fit_res['slope_lsb_per_g']:.4f}" if fit_res else "-",
                "最大非线性度_pct": f"{fit_res['max_nonlinearity_pct']:.3f}%" if fit_res else "-",
                "Span": cal_info.get("Span", "-"),
                "ADJ_HEX": cal_info.get("ADJ_HEX", "-"),
                "状态": "Fail(异常跳变/重启)" if merged_info.get("is_fault") else cal_info.get("状态", rec.get("status_msg", "-")),
                "异常诊断": "; ".join(merged_info.get("fault_reasons", [])) if merged_info.get("is_fault") else "-",
            })

            if generate_plots and len(merged_info["merged_raw"]) > 0:
                safe_name = str(col_key).replace("/", "_").replace("\\", "_")
                wf_path = os.path.join(merged_plot_dir, f"{safe_name}_DualAxis_Merged_Waveform.png")
                cent_processor.create_dual_axis_merged_waveform_plot(
                    series_axis1=ser1,
                    series_axis2=ser2,
                    p1_res=merged_info["p1_res"],
                    p2_res=merged_info["p2_res"],
                    title=f"{centrifuge_id} 双轴合流原始波形 | {col_key} (Axis1:{len(p1_nz)}台阶 + Axis2:{len(p2_nz)}台阶)",
                    output_path=wf_path,
                )
                plot_files.append(wf_path)

                if merged_info["combined_segments"]:
                    st_path = os.path.join(merged_plot_dir, f"{safe_name}_DualAxis_Merged_Staircase.png")
                    cent_processor.create_dual_axis_staircase_plot(
                        combined_segments=merged_info["combined_segments"],
                        title=f"{centrifuge_id} 双轴合并稳态阶梯图 | {col_key} (共{len(merged_info['combined_segments'])}级台阶)",
                        output_path=st_path,
                    )
                    plot_files.append(st_path)

                if fit_res:
                    nl_csv_path = os.path.join(merged_plot_dir, f"{safe_name}_Nonlinearity_Analysis.csv")
                    pd.DataFrame({
                        "Acceleration_g": fit_res["accel_g"],
                        "ActualOutput_LSB": fit_res["actual_lsb"],
                        "FittedOutput_LSB": fit_res["fitted_lsb"],
                        "NonLinearity_%": fit_res["nonlinearity_pct"],
                        "Slope_LSB_per_g": fit_res["slope_lsb_per_g"],
                    }).to_csv(nl_csv_path, index=False, encoding="utf-8-sig")

                    nl_png_path = os.path.join(merged_plot_dir, f"{safe_name}_Nonlinearity_Fitting.png")
                    cent_processor.create_nonlinearity_fitting_plot(
                        fit_result=fit_res,
                        title=f"{centrifuge_id} 线性拟合与非线性度 | {col_key}",
                        output_path=nl_png_path,
                    )
                    plot_files.append(nl_png_path)

        # 导出合并后的原始码值 CSV (含 Point_Index 列，横坐标=点的个数，纵坐标=码值)
        merged_raw_csv = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_Merged_RawData_{timestamp}_{lot_id}.csv")
        self._write_series_matrix_csv(merged_raw_csv, merged_raw_cols)

        # 导出合并后的稳态阶梯 CSV (复现 _between_edges_processed_merge.csv)
        merged_stair_csv = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_Merged_StaircaseData_{timestamp}_{lot_id}.csv")
        self._write_series_matrix_csv(merged_stair_csv, merged_stair_cols)

        # 导出双轴合流汇总表
        summary_csv = os.path.join(lot_dir, f"CrashSensor_{centrifuge_id}_ProcessedData2_DualAxis_Summary_{timestamp}_{lot_id}.csv")
        self._write_csv(summary_csv, summary_rows)

        # 导出全通道合流总览图 (纵坐标=码值 LSB，横坐标=点的个数)
        overview_png = None
        if generate_plots and overview_entries:
            overview_png = os.path.join(process_root, f"All_Channels_DualAxis_Overview_{timestamp}.png")
            n_ch = len(overview_entries)
            ncols = min(3, n_ch)
            nrows = (n_ch + ncols - 1) // ncols
            fig, axes = plt.subplots(nrows, ncols, figsize=(5.2 * ncols, 3.0 * nrows), squeeze=False)
            v_lim = getattr(cent_processor, "valid_code_limit", 480.0)
            for idx, (label, a1, a2) in enumerate(overview_entries):
                ax = axes[idx // ncols][idx % ncols]
                n1 = len(a1)
                if n1 > 0:
                    m1 = (a1 >= -v_lim) & (a1 <= v_lim) if v_lim and v_lim > 0 else np.ones(n1, dtype=bool)
                    x1_v = np.where(m1)[0]
                    y1_v = a1[m1]
                    if len(y1_v) > 0:
                        st1 = max(1, len(y1_v) // 3000)
                        ax.plot(x1_v[::st1], y1_v[::st1], color="#1565C0", linewidth=0.8, label="Axis1")
                if len(a2) > 0:
                    m2 = (a2 >= -v_lim) & (a2 <= v_lim) if v_lim and v_lim > 0 else np.ones(len(a2), dtype=bool)
                    x2_v = np.where(m2)[0]
                    y2_v = a2[m2]
                    if len(y2_v) > 0:
                        st2 = max(1, len(y2_v) // 3000)
                        ax.plot(x2_v[::st2] + n1, y2_v[::st2], color="#EF6C00", linewidth=0.8, label="Axis2")
                if n1 > 0 and len(a2) > 0:
                    ax.axvline(x=n1, color="#455A64", linestyle="--", linewidth=0.7)
                ax.axhline(y=0, color="#90A4AE", linestyle=":", linewidth=0.6)
                ax.set_title(label, fontsize=9)
                ax.set_xlabel("点的个数", fontsize=8)
                ax.set_ylabel("码值 (LSB)", fontsize=8)
                ax.tick_params(labelsize=7)
                ax.grid(True, linestyle=":", alpha=0.5)
                if idx == 0:
                    ax.legend(fontsize=7, loc="best")
            for empty_idx in range(n_ch, nrows * ncols):
                axes[empty_idx // ncols][empty_idx % ncols].axis("off")
            fig.suptitle(f"{centrifuge_id} {lot_id} 全通道双轴合流波形总览 (纵坐标: 码值 LSB / 横坐标: 点的个数)", fontsize=11)
            fig.tight_layout(rect=[0, 0, 1, 0.96])
            fig.savefig(overview_png, dpi=140)
            plt.close(fig)
            plot_files.append(overview_png)

        return {
            "merged_raw_csv": merged_raw_csv,
            "merged_staircase_csv": merged_stair_csv,
            "dual_axis_summary_csv": summary_csv,
            "process_root": process_root,
            "merged_plot_dir": merged_plot_dir,
            "overview_png": overview_png,
            "plot_files": plot_files,
            "channel_merged_map": channel_merged_map,
            "summary_rows": summary_rows,
        }

    @staticmethod
    def _write_series_matrix_csv(csv_path: str, cols_dict: Dict[str, Any]):
        """高效写入多通道时序矩阵 CSV，第一列固定为 Point_Index (点的个数 0, 1, 2, ...)，其余各列为各芯片码值 (LSB)"""
        import numpy as np

        os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
        if not cols_dict:
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("Point_Index,No_Valid_Data\n")
            return

        max_len = max((len(v) for v in cols_dict.values()), default=0)
        if max_len == 0:
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                f.write("Point_Index,No_Valid_Data\n")
            return

        data_frame_dict: Dict[str, Any] = {"Point_Index": np.arange(max_len, dtype=np.int64)}
        for col_name, arr in cols_dict.items():
            a = np.asarray(arr, dtype=np.float64)
            if len(a) < max_len:
                padded = np.full(max_len, np.nan, dtype=np.float64)
                padded[: len(a)] = a
                data_frame_dict[col_name] = padded
            else:
                data_frame_dict[col_name] = a[:max_len]

        df = pd.DataFrame(data_frame_dict)
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    def export_per_chip_register_configs(
        self,
        lot_dir: str,
        timestamp: str,
        lot_id: str,
        normal_list: List[Dict[str, Any]],
        calibration_processor: Any,
    ) -> Dict[str, Any]:
        """
        为每颗标定通过的芯片单独生成一份寄存器配置文件 (`{dev_code}_cal_registers.txt`)
        以及整批寄存器配置汇总表 (`All_Chips_Cal_Registers_{ts}_{lot}.csv`)。
        单芯片文件格式严格对齐附件 1.txt:
            5b xx
            5a xx
            58 xx
            57 xx
            55 xx
            54 xx
        """
        reg_dir = os.path.join(lot_dir, "Calibration_Registers")
        os.makedirs(reg_dir, exist_ok=True)

        # 清理旧时间戳的汇总 CSV 及该批次历史残留的标定 TXT，确保命名与最新标定结果严格一致
        try:
            for f in os.listdir(reg_dir):
                if (
                    (f.startswith("All_Chips_Cal_Registers_") and f.endswith(f"_{lot_id}.csv"))
                    or f.endswith("_cal_registers.txt")
                    or f.endswith("-after-calibration.txt")
                    or f.endswith("-calibration-data.txt")
                ):
                    os.remove(os.path.join(reg_dir, f))
        except Exception:
            pass

        chip_files: List[str] = []
        summary_rows: List[Dict[str, Any]] = []

        for item in normal_list:
            dev_code = self.normalize_device_code_12(item.get("芯片编号_HEX", ""))
            if not dev_code or set(dev_code) == {"0"}:
                continue

            default_extras = getattr(
                calibration_processor,
                "DEFAULT_EXTRA_REGISTERS",
                {
                    "64": "03", "63": "E8", "61": "00", "60": "0A",
                    "5e": "07", "5d": "DF", "4b": "14", "49": "00",
                    "40": "24", "3f": "82", "3d": "D1", "3a": "24",
                    "39": "0E", "37": "00", "36": "00", "33": "10",
                    "69": "-5 >=10",
                },
            )
            reg_bytes = {
                "5b": item.get("Reg_5b"),
                "5a": item.get("Reg_5a"),
                "58": item.get("Reg_58"),
                "57": item.get("Reg_57"),
                "55": item.get("Reg_55"),
                "54": item.get("Reg_54"),
            }
            for ek, ev in default_extras.items():
                reg_bytes[ek] = item.get(f"Reg_{ek}") or ev
            # 若 normal_list 中缺失字节字段，尝试从 Axis1/Axis2 均值反算 (并扣除各自 0g 零位均值)
            if any(not v or v == "-" for k, v in reg_bytes.items() if k in ("5b", "5a", "58", "57", "55", "54")):
                try:
                    ax1 = float(item.get("Axis1_均值"))
                    ax2 = float(item.get("Axis2_均值"))
                    ax1_z = float(item.get("Axis1_零位均值") or 0.0)
                    ax2_z = float(item.get("Axis2_零位均值") or 0.0)
                    fixture = str(item.get("工装类别", "P")).upper()
                    pos_v = ax1 if fixture == "P" else ax2
                    neg_v = ax2 if fixture == "P" else ax1
                    pos_z = ax1_z if fixture == "P" else ax2_z
                    neg_z = ax2_z if fixture == "P" else ax1_z
                    calc = calibration_processor.calculate_calibration_registers(
                        pos_v, neg_v, pos_zero_mean=pos_z, neg_zero_mean=neg_z
                    )
                    reg_bytes = calc["register_bytes"]
                    adj_min_h = calc["adj_min_hex"]
                    adj_max_h = calc["adj_max_hex"]
                    adj_maxh_h = calc["adj_maxh_hex"]
                    adj_32_h = calc["adj_32_hex"]
                except Exception:
                    continue
            else:
                adj_min_h = item.get("ADJ_MIN_HEX(5B5A)", item.get("ADJ_MIN_HEX(5b5a)", "-"))
                adj_max_h = item.get("ADJ_MAX_HEX(5857)", "-")
                adj_maxh_h = item.get("ADJ_MAXH_HEX(5554)", "-")
                adj_32_h = item.get("ADJ_32_HEX", "-")

            norm_reg_bytes: Dict[str, str] = {}
            for k, v in reg_bytes.items():
                nv = (
                    calibration_processor.normalize_register_rule_value(v)
                    if hasattr(calibration_processor, "normalize_register_rule_value")
                    else str(v).strip().upper()
                )
                if nv is not None:
                    norm_reg_bytes[k] = nv
            reg_bytes = norm_reg_bytes
            safe_code = dev_code.replace("/", "_").replace("\\", "_")
            txt_path = os.path.join(reg_dir, f"{safe_code}-calibration-data.txt")
            content = calibration_processor.format_register_config_text(reg_bytes)
            with open(txt_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
            chip_files.append(txt_path)

            summary_rows.append({
                "芯片编号_HEX": dev_code,
                "供电板编号": item.get("供电板编号", ""),
                "通道编号": item.get("通道编号", ""),
                "ADJ_MIN(5B5A)": adj_min_h,
                "ADJ_MAX(5857)": adj_max_h,
                "ADJ_MAXH(5554)": adj_maxh_h,
                "ADJ_32_HEX": adj_32_h,
                "5B": reg_bytes["5b"],
                "5A": reg_bytes["5a"],
                "58": reg_bytes["58"],
                "57": reg_bytes["57"],
                "55": reg_bytes["55"],
                "54": reg_bytes["54"],
                "64": reg_bytes.get("64", "03"),
                "63": reg_bytes.get("63", "E8"),
                "61": reg_bytes.get("61", "00"),
                "60": reg_bytes.get("60", "0A"),
                "5E": reg_bytes.get("5e", "07"),
                "5D": reg_bytes.get("5d", "DF"),
                "4B": reg_bytes.get("4b", "14"),
                "49": reg_bytes.get("49", "00"),
                "40": reg_bytes.get("40", "24"),
                "3F": reg_bytes.get("3f", "82"),
                "3D": reg_bytes.get("3d", "D1"),
                "3A": reg_bytes.get("3a", "24"),
                "39": reg_bytes.get("39", "0E"),
                "37": reg_bytes.get("37", "00"),
                "36": reg_bytes.get("36", "00"),
                "33": reg_bytes.get("33", "10"),
                "69": reg_bytes.get("69", "-5 >=10"),
                "配置文件路径": os.path.abspath(txt_path),
            })

        summary_csv = os.path.join(reg_dir, f"All_Chips_Cal_Registers_{timestamp}_{lot_id}.csv")
        self._write_csv(summary_csv, summary_rows)

        return {
            "reg_dir": reg_dir,
            "chip_files": chip_files,
            "summary_csv": summary_csv,
        }

    @staticmethod
    def normalize_device_code_12(raw_code: Any) -> str:
        """
        将芯片器件码规范还原为文档要求的 12 位前导零补齐大写 HEX 字符串 (CFG29:04X + CFG28:04X + CFG27:04X):
        - '35810005' -> '000035810005' (修复 Excel 吞掉前导 0000)
        - '35810005.0' / '3.5810005E+07' -> '000035810005'
        - '00003581000A' -> '00003581000A'
        - '000300020001' -> '000300020001'
        - 'CH_B3S1' (无ID占位) -> 保持原样
        """
        import re
        s = str(raw_code or "").strip().strip('"').strip("'").lstrip("=")
        s = s.strip('"').strip("'").strip()
        if not s or s == "-":
            return ""
        if s.upper().startswith("CH_"):
            return s
        # 处理 Excel 浮点/科学计数法格式
        if re.match(r"^\d+\.\d+$", s) or re.match(r"^\d+(\.\d+)?[eE][+-]?\d+$", s):
            try:
                fval = float(s)
                if fval.is_integer() and fval >= 0:
                    s = str(int(fval))
            except Exception:
                pass
        s_up = s.upper()
        if re.match(r"^[0-9A-F]{1,12}$", s_up):
            return s_up.zfill(12)
        return s_up

    @classmethod
    def normalize_device_code_11(cls, raw_code: Any) -> str:
        """向后兼容别名：统一规范为 12 位大写 HEX 器件码"""
        return cls.normalize_device_code_12(raw_code)

    @staticmethod
    def _read_processed_data2_dataframe(csv_path: str) -> pd.DataFrame:
        """
        高兼容读取 ProcessedData2 表格 (修复 Windows Excel/WPS 保存后变为 GBK/GB18030/UTF-16/带引号/制表符分隔/xlsx 导致读取失败问题)
        """
        if not csv_path or not os.path.isfile(csv_path):
            raise FileNotFoundError(f"ProcessedData2 文件不存在: {csv_path}")

        ext = os.path.splitext(csv_path)[1].lower()
        if ext in (".xlsx", ".xls"):
            df = pd.read_excel(csv_path, dtype=str).fillna("")
            df.columns = [str(c).strip().strip('"').strip("'").lstrip("\ufeff") for c in df.columns]
            return df

        with open(csv_path, "rb") as fb:
            raw_bytes = fb.read()

        decoded_text = None
        used_enc = None
        for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "cp936", "utf-16", "utf-16-le", "utf-16-be"):
            try:
                decoded_text = raw_bytes.decode(enc)
                used_enc = enc
                break
            except UnicodeDecodeError:
                continue

        if decoded_text is None:
            decoded_text = raw_bytes.decode("gb18030", errors="replace")
            used_enc = "gb18030"

        # 探测分隔符 (兼容逗号、制表符、分号)
        first_line = ""
        for ln in decoded_text.splitlines():
            if ln.strip():
                first_line = ln
                break
        sep = ","
        if first_line.count("\t") > first_line.count(","):
            sep = "\t"
        elif first_line.count(";") > first_line.count(",") and first_line.count(",") == 0:
            sep = ";"

        import io
        df = pd.read_csv(io.StringIO(decoded_text), dtype=str, sep=sep).fillna("")
        df.columns = [str(c).strip().strip('"').strip("'").lstrip("\ufeff") for c in df.columns]
        return df

    @classmethod
    def is_processed_data2_csv(cls, csv_path: str) -> bool:
        """判断给定 CSV/Excel 是否为 ProcessedData2 汇总文件 (完整兼容 UTF-8-SIG / GBK / GB18030 / UTF-16 / Excel 重存)"""
        if not csv_path or not os.path.isfile(csv_path):
            return False
        try:
            df = cls._read_processed_data2_dataframe(csv_path)
            cols = list(df.columns)
            if any(k in cols for k in ("峰值平台均值_LSB", "Axis_均值", "检测到台阶数", "识别台阶数", "各台阶稳态均值_LSB")):
                return True
            if any("峰值平台均值" in c for c in cols) or ("状态" in cols and ("工位" in cols or "芯片编号_HEX" in cols)):
                return True
            return False
        except Exception:
            return False

    @classmethod
    def parse_processed_data2_csv(cls, csv_path: str) -> List[Dict[str, Any]]:
        """
        读取并解析 CrashSensor_Centrifuge1_ProcessedData2_Axis{1/2}_{ts}.csv (支持人工在 Excel/WPS 中修改并保存为 GBK/UTF-8 后再合流)。
        返回每行的结构化字典，严格尊重用户手动修改后的 峰值平台均值_LSB 与 状态。
        """
        df = cls._read_processed_data2_dataframe(csv_path)

        def _parse_float(val_str: str) -> Optional[float]:
            s = str(val_str).strip()
            if not s or s in ("-", "nan", "None", "NaN"):
                return None
            try:
                return float(s)
            except ValueError:
                return None

        def _parse_int(val_str: str, default: int = 0) -> int:
            s = str(val_str).strip()
            try:
                return int(float(s))
            except Exception:
                return default

        # 兼容部分列名别名
        peak_col = next((c for c in df.columns if c in ("峰值平台均值_LSB", "Axis_均值") or "峰值平台均值" in c), "峰值平台均值_LSB")
        steps_num_col = next((c for c in df.columns if c in ("检测到台阶数", "识别台阶数")), "检测到台阶数")
        board_col = next((c for c in df.columns if c in ("供电板编号", "板号")), "供电板编号")
        sensor_col = next((c for c in df.columns if c in ("通道编号", "通道")), "通道编号")

        rows: List[Dict[str, Any]] = []
        for _, r in df.iterrows():
            dev_code = cls.normalize_device_code_11(r.get("芯片编号_HEX", ""))
            slot_idx = _parse_int(r.get("工位", ""), default=-1)
            b_id = _parse_int(r.get(board_col, ""), default=(slot_idx // 6 + 1) if slot_idx >= 0 else 1)
            s_id = _parse_int(r.get(sensor_col, ""), default=(slot_idx % 6 + 1) if slot_idx >= 0 else 1)
            if slot_idx < 0 and 1 <= b_id <= 4 and 1 <= s_id <= 6:
                slot_idx = (b_id - 1) * 6 + (s_id - 1)
            if not dev_code and slot_idx < 0:
                continue

            fixture = str(r.get("工装类别", "")).strip().upper()
            if fixture not in ("P", "N"):
                fixture = "N" if b_id in (1, 2) else "P"

            peak_val = _parse_float(r.get(peak_col, ""))
            status_raw = str(r.get("状态", "")).strip()
            status_low = status_raw.lower()
            reason_raw = str(r.get("异常原因", "")).strip()
            if reason_raw == "-":
                reason_raw = ""

            # 状态判定 (修复问题14): 严格以 ProcessedData2 的“状态”列为准，检测到 Pass/Passed 且具备有效峰值平台均值_LSB 即可标定输出，
            # 忽略人工修改状态后残留的异常原因文本，且不在双轴合流阶段二次重判波形
            is_explicit_pass = (
                status_low.startswith("pass")
                or status_low in ("ok", "normal", "valid", "通过", "合格")
            )
            is_nodata = (
                status_low in ("nodata", "missing", "empty", "无数据", "空载", "")
                and peak_val is None
            )
            is_pass = is_explicit_pass and (peak_val is not None)
            is_fail = (not is_pass) and (not is_nodata)

            rows.append({
                "slot_index": slot_idx,
                "board_id": b_id,
                "sensor_id": s_id,
                "can_id": str(r.get("CAN_ID", "")).strip() or f"0x1{b_id}{s_id}",
                "fixture_type": fixture,
                "device_code_11": dev_code or f"CH_B{b_id}S{s_id}",
                "uid_32": str(r.get("完整32位Hex_UID", "-")).strip() or "-",
                "point_count": _parse_int(r.get("采样点数", r.get("点数", "0")), 0),
                "error_code_count": _parse_int(r.get("忽略错误码点数", "0"), 0),
                "max_jump_span": _parse_float(r.get("最大跳变Span_LSB", r.get("有效最大跳变_LSB", "0"))) or 0.0,
                "num_steps": _parse_int(r.get(steps_num_col, "0"), 0),
                "mean_0": _parse_float(r.get("0g基线均值_LSB", r.get("零位均值_LSB", ""))),
                "steps_str": str(r.get("各台阶稳态均值_LSB", r.get("各台阶均值_LSB", "-"))).strip() or "-",
                "peak_mean": peak_val,
                "status_raw": status_raw,
                "is_fail": is_fail,
                "is_nodata": is_nodata,
                "is_pass": is_pass,
                "fault_reason": reason_raw,
            })

        return rows

    @classmethod
    def pair_processed_data2_files(
        cls,
        proc2_axis1_csv: str,
        proc2_axis2_csv: str,
        lot_id: str = "LOT1",
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        基于 ProcessedData2_Axis1 与 ProcessedData2_Axis2 执行双轴合流配对 (修复问题13):
        - 优先按有效芯片编号_HEX 精确配对，其次按物理工位 slot_index 配对；
        - 严格尊重操作员对 ProcessedData2 的人工修改 (峰值平台均值_LSB、状态、异常原因)；
        - 返回 (tested_list 供 classify_devices 分类标定, summary_rows 供导出双轴合流汇总表)。
        """
        rows1 = cls.parse_processed_data2_csv(proc2_axis1_csv)
        rows2 = cls.parse_processed_data2_csv(proc2_axis2_csv)

        def _norm_code(code: str) -> str:
            c = str(code or "").strip().upper()
            if not c or c.startswith("CH_") or set(c) == {"0"}:
                return ""
            return c.lstrip("0")

        r2_by_code: Dict[str, List[int]] = {}
        for idx, r2 in enumerate(rows2):
            nc2 = _norm_code(r2["device_code_11"])
            if nc2:
                r2_by_code.setdefault(nc2, []).append(idx)

        # 严禁同槽位兜底：仅按有效器件码严格一一配对，无有效器件码直接判 Fail，且仅以“峰值平台均值_LSB”与“状态”两列为参考
        consumed_r2 = set()
        paired_pairs: List[Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]] = []

        for r1 in rows1:
            nc1 = _norm_code(r1["device_code_11"])
            m_idx = None
            if nc1 and nc1 in r2_by_code:
                avail = [idx2 for idx2 in r2_by_code[nc1] if idx2 not in consumed_r2]
                if avail:
                    m_idx = avail[0]
                    consumed_r2.add(m_idx)
            paired_pairs.append((r1, rows2[m_idx] if m_idx is not None else None))

        for idx, r2 in enumerate(rows2):
            if idx not in consumed_r2:
                paired_pairs.append((None, r2))

        tested_list: List[Dict[str, Any]] = []
        summary_rows: List[Dict[str, Any]] = []

        for r1, r2 in paired_pairs:
            # 位置摆放按 Axis2 物理工位为准 (无 Axis2 时回退到 Axis1)，方便操作员对照当前工装直接拣选 Pass/Fail 芯片
            pos_ref = r2 or r1
            if pos_ref is None:
                continue
            slot_idx = pos_ref["slot_index"]
            b_id = pos_ref["board_id"]
            s_id = pos_ref["sensor_id"]
            can_id = pos_ref["can_id"]
            # 工装极性分区优先沿用 Axis1 (保证极性门禁 P: Axis1>0/Axis2<0, N: Axis1<0/Axis2>0 一致)
            fixture = (r1 or r2)["fixture_type"]
            c1_str = r1["device_code_11"] if r1 else ""
            c2_str = r2["device_code_11"] if r2 else ""
            # 优先保留含前导零的完整芯片编号 (防止 Excel 另存把 00035810001 变成 35810001)
            if c1_str and c2_str and not c1_str.startswith("CH_") and not c2_str.startswith("CH_"):
                dev_code = c1_str if len(c1_str) >= len(c2_str) else c2_str
            else:
                dev_code = c1_str or c2_str or "00000000000"
            uid = (r1["uid_32"] if (r1 and r1["uid_32"] != "-") else None) or (r2["uid_32"] if r2 else "-")

            has_valid_code = bool(_norm_code(dev_code))
            fault_msgs = []
            if not has_valid_code:
                fault_msgs.append("无有效器件ID(严禁同槽位兜底)")
            if r1 and r1["is_fail"]:
                fault_msgs.append("Axis1未通过(Fail)")
            if r2 and r2["is_fail"]:
                fault_msgs.append("Axis2未通过(Fail)")

            ax1_mean = r1["peak_mean"] if (r1 and r1["is_pass"]) else None
            ax2_mean = r2["peak_mean"] if (r2 and r2["is_pass"]) else None
            ax1_zero = r1["mean_0"] if (r1 and r1.get("mean_0") is not None) else 0.0
            ax2_zero = r2["mean_0"] if (r2 and r2.get("mean_0") is not None) else 0.0
            is_valid = len(fault_msgs) == 0

            tested_list.append({
                "device_code_11": dev_code,
                "uid_32": uid,
                "can_id": can_id,
                "board_id": b_id,
                "sensor_id": s_id,
                "slot_index": slot_idx,
                "has_axis1": r1 is not None,
                "has_axis2": r2 is not None,
                "fixture_type": fixture,
                "is_valid": is_valid,
                "error_type": "单轴数据未Pass" if not is_valid else "",
                "status_msg": "; ".join(fault_msgs) if fault_msgs else "正常",
                "Axis1_Mean": ax1_mean,
                "Axis2_Mean": ax2_mean,
                "Axis1_Zero": ax1_zero,
                "Axis2_Zero": ax2_zero,
                "lot_id": lot_id,
            })

            summary_rows.append({
                "工位": slot_idx,
                "供电板编号": b_id,
                "通道编号": s_id,
                "CAN_ID": can_id,
                "工装类别": fixture,
                "芯片编号_HEX": dev_code,
                "完整32位Hex_UID": uid,
                "Axis1_点数": r1["point_count"] if r1 else 0,
                "Axis2_点数": r2["point_count"] if r2 else 0,
                "Axis1_台阶数": r1["num_steps"] if r1 else 0,
                "Axis2_台阶数": r2["num_steps"] if r2 else 0,
                "Axis1_各台阶均值_LSB": r1["steps_str"] if r1 else "-",
                "Axis2_各台阶均值_LSB": r2["steps_str"] if r2 else "-",
                "Axis1_零位均值_LSB": f"{ax1_zero:.2f}" if r1 else "-",
                "Axis2_零位均值_LSB": f"{ax2_zero:.2f}" if r2 else "-",
                "Axis1_峰值均值_LSB": f"{ax1_mean:.2f}" if ax1_mean is not None else "-",
                "Axis2_峰值均值_LSB": f"{ax2_mean:.2f}" if ax2_mean is not None else "-",
                "Axis1_扣零偏净值_LSB": f"{(ax1_mean - ax1_zero):.2f}" if ax1_mean is not None else "-",
                "Axis2_扣零偏净值_LSB": f"{(ax2_mean - ax2_zero):.2f}" if ax2_mean is not None else "-",
                "状态": "Fail" if not is_valid else ("Passed" if (ax1_mean is not None and ax2_mean is not None) else "Rework"),
                "异常诊断": "; ".join(fault_msgs) if fault_msgs else "-",
            })

        return tested_list, summary_rows
