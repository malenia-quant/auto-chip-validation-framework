"""
CrashSensor 离心机测试数据自动化处理软件主程序入口
支持 GUI 交互控制台与 CLI 批处理模式
"""

import os
import sys
import argparse
import datetime
import re

# 确保 processor 模块正确加入路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from processor.can_data_parser import CentrifugeCANParser
from processor.centrifuge_processor import CentrifugeProcessor
from processor.calibration_processor import CalibrationProcessor
from processor.result_consolidator import ResultConsolidator, DataMerger


def run_cli_batch(lot_id: str, axis1_file: str, axis2_file: str, output_base: str = "Data_Consolidation"):
    """CLI 批处理全自动流"""
    print(f"=== CrashSensor 离心机数据批处理 (LOT: {lot_id}) ===")
    can_parser = CentrifugeCANParser()
    cent_processor = CentrifugeProcessor()
    cal_processor = CalibrationProcessor()
    consolidator = ResultConsolidator(base_output_dir=output_base)

    print(f"[1/4] 解析 Axis1 文件: {axis1_file}...")
    ax1_parsed = can_parser.parse_can_raw_csv(axis1_file)
    series1 = can_parser.extract_dynamic_acceleration_series(axis1_file)
    print(f" -> 4-in-1 芯片命名完成 (共 {len(ax1_parsed['filenames_4in1'])} 组)")

    print(f"[2/4] 解析 Axis2 文件: {axis2_file}...")
    ax2_parsed = can_parser.parse_can_raw_csv(axis2_file)
    series2 = can_parser.extract_dynamic_acceleration_series(axis2_file)

    fixture_map = {s: ("N" if (s // 6 + 1) in (1, 2) else "P") for s in range(24)}
    analysis1 = cent_processor.analyze_slot_plateaus(series1, "Axis1", fixture_map)
    analysis2 = cent_processor.analyze_slot_plateaus(series2, "Axis2", fixture_map)

    print(f"[3/4] 双轴数据合流配对、多台阶解析与标定计算...")
    paired_records = consolidator.pair_dual_axis_slots(
        ax1_slots=ax1_parsed["slots"],
        ax2_slots=ax2_parsed["slots"],
        series1=series1,
        series2=series2,
        lot_id=lot_id,
    )

    tested_list = []
    for rec in paired_records:
        s1 = rec["slot_index"]
        s2 = rec["axis2_slot_index"]
        if not rec["is_valid"]:
            rec["Axis1_Mean"] = None
            rec["Axis2_Mean"] = None
            tested_list.append({
                "device_code_11": rec["device_code_11"],
                "uid_32": rec["uid_32"],
                "can_id": rec["can_id"],
                "board_id": rec["board_id"],
                "sensor_id": rec["sensor_id"],
                "slot_index": s1,
                "fixture_type": rec["fixture_type"],
                "is_valid": False,
                "status_msg": rec["status_msg"],
                "Axis1_Mean": None,
                "Axis2_Mean": None,
                "lot_id": lot_id,
            })
            continue

        has_a1_data = bool(rec["series_axis1"]) and (rec["has_axis1_id"] or rec["missing_id_frame"])
        has_a2_data = bool(rec["series_axis2"]) and (rec["has_axis2_id"] or rec["missing_id_frame"])
        a1_info = analysis1.get(s1, {})
        a2_info = analysis2.get(s2, {})
        ax1_mean = a1_info.get("peak_mean") if has_a1_data else None
        ax2_mean = a2_info.get("peak_mean") if has_a2_data else None
        rec["Axis1_Mean"] = ax1_mean
        rec["Axis2_Mean"] = ax2_mean

        fault_msgs = []
        if has_a1_data and a1_info.get("is_fault"):
            fault_msgs.extend([f"Axis1:{r}" for r in a1_info.get("fault_reasons", [])])
        if has_a2_data and a2_info.get("is_fault"):
            fault_msgs.extend([f"Axis2:{r}" for r in a2_info.get("fault_reasons", [])])

        tested_list.append({
            "device_code_11": rec["device_code_11"],
            "uid_32": rec["uid_32"],
            "can_id": rec["can_id"],
            "board_id": rec["board_id"],
            "sensor_id": rec["sensor_id"],
            "slot_index": s1,
            "fixture_type": rec["fixture_type"],
            "is_valid": (len(fault_msgs) == 0),
            "status_msg": "; ".join(fault_msgs) if fault_msgs else rec["status_msg"],
            "Axis1_Mean": ax1_mean,
            "Axis2_Mean": ax2_mean,
            "lot_id": lot_id,
        })

    normal, rework, abnormal = consolidator.classify_devices(tested_list, calibration_processor=cal_processor)

    print(f"[4/4] 产出三清单、双轴合流过程文件与归档目录树...")
    # 尝试从输入文件名中提取日期与时间戳 (如 20260907_120000)
    ts_match = re.search(r"(\d{8}_\d{6})", axis1_file)
    ts = ts_match.group(1) if ts_match else datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    date_str = ts.split("_")[0] if "_" in ts else ts[:8]

    dirs = consolidator.organize_directories(date_str=date_str, lot_id=lot_id)
    out_files = consolidator.export_tri_lists(dirs["daily_dir"], ts, normal, rework, abnormal)
    cal_file = consolidator.export_calibration_file(dirs["calibration_dir"], ts, lot_id, normal)

    cal_lookup = {}
    for it in normal:
        cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": it.get("Span", "-"), "ADJ_HEX": it.get("ADJ_HEX", "-"), "状态": "Passed"}
    for it in rework:
        cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": "-", "ADJ_HEX": "-", "状态": f"Rework({it.get('缺失轴向', '')})"}
    for it in abnormal:
        cal_lookup[str(it.get("芯片编号_HEX"))] = {"Span": it.get("Span", "-"), "ADJ_HEX": "-", "状态": f"Fail({it.get('异常类型', '')})"}

    dual_artifacts = consolidator.export_dual_axis_process_artifacts(
        lot_dir=dirs["normal_lot_dir"],
        timestamp=ts,
        lot_id=lot_id,
        paired_records=paired_records,
        cent_processor=cent_processor,
        centrifuge_id="Centrifuge1",
        cal_lookup=cal_lookup,
        generate_plots=True,
    )
    reg_artifacts = consolidator.export_per_chip_register_configs(
        lot_dir=dirs["normal_lot_dir"],
        timestamp=ts,
        lot_id=lot_id,
        normal_list=normal,
        calibration_processor=cal_processor,
    )

    total = len(normal) + len(rework) + len(abnormal)
    yield_rate = (len(normal) / total * 100) if total > 0 else 0.0

    print("=" * 60)
    print(f"批次测试处理完成！")
    print(f"总工位数: {total} | 正常 (Normal): {len(normal)} | 待复测 (Rework): {len(rework)} | 异常 (Abnormal): {len(abnormal)}")
    print(f"直通良率 (Yield Rate): {yield_rate:.1f}%")
    print(f"三清单导出路径 (日目录): {dirs['daily_dir']}")
    print(f"标定汇总导出路径 (月目录): {cal_file}")
    print(f"单芯片标定寄存器配置 ({len(reg_artifacts['chip_files'])} 颗): {reg_artifacts['reg_dir']}")
    print(f"双轴合流原始码值 CSV: {dual_artifacts['merged_raw_csv']}")
    print(f"双轴合流稳态阶梯 CSV: {dual_artifacts['merged_staircase_csv']}")
    print(f"双轴合流过程图谱 ({len(dual_artifacts['plot_files'])} 张): {dual_artifacts['merged_plot_dir']}")
    print("=" * 60)


def main():
    parser = argparse.ArgumentParser(description="CrashSensor 离心机测试数据自动化处理软件")
    parser.add_argument("--mode", choices=["gui", "cli"], default="gui", help="运行模式: gui 或 cli")
    parser.add_argument("--lot", default="LOT1", help="LOT 批次号")
    parser.add_argument("--axis1", help="Axis1 原始 CAN CSV 路径 (CLI 模式必填)")
    parser.add_argument("--axis2", help="Axis2 原始 CAN CSV 路径 (CLI 模式必填)")
    parser.add_argument("--output", default="Data_Consolidation", help="输出根目录")

    args = parser.parse_args()

    if args.mode == "gui":
        from gui import CentrifugeGUI
        import tkinter as tk
        root = tk.Tk()
        app = CentrifugeGUI(root)
        root.mainloop()
    elif args.mode == "cli":
        if not args.axis1 or not args.axis2:
            print("错误: CLI 模式下必须提供 --axis1 与 --axis2 参数！")
            sys.exit(1)
        run_cli_batch(args.lot, args.axis1, args.axis2, args.output)


if __name__ == "__main__":
    main()
