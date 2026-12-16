"""
ResultConsolidator 与 DataMerger 单元测试用例集
对应 TC-POLAR-001, TC-MERG-001, TC-CLOSE-001, TC-LIST-001
"""

import os
import sys
import pandas as pd
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data_processor")))

from processor.result_consolidator import ResultConsolidator, DataMerger
from processor.calibration_processor import CalibrationProcessor


class TestResultConsolidatorAndMerger:
    """测试结果分流、A/B 极性对齐、数据缝合与良率闭环流转"""

    def test_fixture_ab_polarity_alignment(self):
        """TC-POLAR-001: 校验 P/N 夹具在 Axis1 与 Axis2 时的物理受力极性 (需求 8)"""
        merger = DataMerger()

        # Axis1: P 正 N 负
        assert merger.resolve_physical_polarity("P", "Axis1", 850.0) == 850.0
        assert merger.resolve_physical_polarity("N", "Axis1", 850.0) == -850.0

        # Axis2: P 负 N 正 (翻转工装后受力方向互换)
        assert merger.resolve_physical_polarity("P", "Axis2", 850.0) == -850.0
        assert merger.resolve_physical_polarity("N", "Axis2", 850.0) == 850.0

    def test_data_merger_stitch_logic(self):
        """TC-MERG-001: 原 LOT1 缺失 Axis2 的条目与 Rework_Lot 补测条目缝合"""
        merger = DataMerger()

        # 原主数据表 (芯片 1 缺 Axis2，芯片 2 双轴正常)
        lot_df = pd.DataFrame([
            {
                "device_code_11": "00030020001",
                "fixture_type": "P",
                "Axis1_Mean": 850.0,
                "Axis2_Mean": None,
                "rework_status": "Pending",
            },
            {
                "device_code_11": "00030020002",
                "fixture_type": "N",
                "Axis1_Mean": -840.0,
                "Axis2_Mean": 845.0,
                "rework_status": "Passed",
            }
        ])

        # 补测数据表 (仅重测 Axis2)
        rework_df = pd.DataFrame([
            {
                "device_code_11": "00030020001",
                "rework_reading": 855.0,  # 原始读数
            }
        ])

        merged = merger.merge_lot_with_rework(lot_df, rework_df, rework_axis="Axis2")

        # 校验芯片 1 的 Axis2 是否被成功缝合并完成极性对齐 (工装 P 在 Axis2 为负)
        row1 = merged[merged["device_code_11"] == "00030020001"].iloc[0]
        assert row1["Axis2_Mean"] == -855.0
        assert row1["rework_status"] == "Resolved"

        # 校验未参与补测的芯片 2 保持原样
        row2 = merged[merged["device_code_11"] == "00030020002"].iloc[0]
        assert row2["Axis2_Mean"] == 845.0

    def test_tri_lists_classification_and_export(self, tmp_path):
        """TC-LIST-001: 校验三清单分类分流与导出"""
        cal_proc = CalibrationProcessor(span_min=600.0, span_max=3600.0)
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        devices = [
            # 1. 正常合格件 (双轴齐全且过门禁，板3为 25C 正向区 P: Axis1>0, Axis2<0)
            {
                "device_code_11": "00030020001",
                "uid_32": "UID001",
                "board_id": 3,
                "sensor_id": 1,
                "fixture_type": "P",
                "is_valid": True,
                "Axis1_Mean": 850.0,
                "Axis2_Mean": -850.0,
            },
            # 2. 缺轴件 (缺 Axis2，进入 Rework)
            {
                "device_code_11": "00030020002",
                "uid_32": "UID002",
                "board_id": 3,
                "sensor_id": 2,
                "fixture_type": "P",
                "is_valid": True,
                "Axis1_Mean": 850.0,
                "Axis2_Mean": None,
            },
            # 3. 硬件断路通信故障件 (进入 Abnormal)
            {
                "device_code_11": "00000000000",
                "can_id": "0x133",
                "board_id": 3,
                "sensor_id": 3,
                "fixture_type": "P",
                "is_valid": False,
                "status_msg": "第 2 组数据状态异常 (Status: 0x01)",
            },
        ]

        normal, rework, abnormal = consolidator.classify_devices(devices, calibration_processor=cal_proc)

        assert len(normal) == 1
        assert normal[0]["芯片编号_HEX"] == "00030020001"
        assert normal[0]["ADJ_HEX"] != "-"

        assert len(rework) == 1
        assert rework[0]["芯片编号_HEX"] == "00030020002"
        assert rework[0]["缺失轴向"] == "Axis2"

        assert len(abnormal) == 1
        assert abnormal[0]["供电板编号"] == 3
        assert abnormal[0]["通道编号"] == 3

        # 导出测试
        out_paths = consolidator.export_tri_lists(str(tmp_path), "20260818", normal, rework, abnormal)
        assert os.path.exists(out_paths["normal"])
        assert os.path.exists(out_paths["rework"])
        assert os.path.exists(out_paths["abnormal"])

    def test_rework_to_normal_yield_closure(self, tmp_path):
        """TC-CLOSE-001: 校验补测成功后 Rework 更新为 Resolved 并追加 Normal 清单"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        rework_file = tmp_path / "Rework_List_test.csv"
        normal_file = tmp_path / "Normal_List_test.csv"

        df_init_rework = pd.DataFrame([
            {"芯片编号_HEX": "00030020002", "复测状态": "Pending", "缺失轴向": "Axis2"}
        ])
        df_init_rework.to_csv(rework_file, index=False, encoding="utf-8-sig")

        df_init_normal = pd.DataFrame([
            {"芯片编号_HEX": "00030020001", "状态": "Passed"}
        ])
        df_init_normal.to_csv(normal_file, index=False, encoding="utf-8-sig")

        # 触发良率闭环更新
        resolved_details = [
            {"芯片编号_HEX": "00030020002", "状态": "Passed"}
        ]
        consolidator.update_rework_to_normal_closure(
            str(rework_file),
            str(normal_file),
            resolved_device_codes=["00030020002"],
            resolved_details=resolved_details
        )

        # 检验 Rework 状态变为 Resolved
        df_rw_after = pd.read_csv(rework_file, dtype=str)
        matched = df_rw_after.loc[df_rw_after["芯片编号_HEX"].str.strip() == "00030020002", "复测状态"]
        assert len(matched) > 0
        assert matched.iloc[0].strip() == "Resolved"

        # 检验 Normal 文件追加了 00030020002，总数变成 2
        df_nm_after = pd.read_csv(normal_file, dtype=str)
        assert len(df_nm_after) == 2
        assert "00030020002" in df_nm_after["芯片编号_HEX"].str.strip().values

    def test_fixture_polarity_inversion_gate(self):
        """测试工装极性门禁：防止首测时因工装接反导致两个轴向均为负或均为正，误用 max/min 掩盖错误"""
        consolidator = ResultConsolidator()

        inverted_devices = [
            # 异常案例 1: 正向工装 P (25C) 接反，导致 Axis1 读数为负 (-850)，Axis2 读数为负 (-840) (P要求 Axis1>0)
            {
                "device_code_11": "00030020001",
                "uid_32": "UID001",
                "board_id": 3,
                "sensor_id": 1,
                "fixture_type": "P",
                "is_valid": True,
                "Axis1_Mean": -850.0,
                "Axis2_Mean": -840.0,
            },
            # 异常案例 2: 负向工装 N (25A) 接反，导致 Axis1 为正 (+850)，Axis2 为负 (-850) (N要求 Axis1<0, Axis2>0)
            {
                "device_code_11": "00030020002",
                "uid_32": "UID002",
                "board_id": 1,
                "sensor_id": 1,
                "fixture_type": "N",
                "is_valid": True,
                "Axis1_Mean": 850.0,
                "Axis2_Mean": -850.0,
            }
        ]

        normal, rework, abnormal = consolidator.classify_devices(inverted_devices)

        # 两个异常件必须全部被门禁拦截，严禁进入 Normal 列表
        assert len(normal) == 0
        assert len(abnormal) == 2
        assert abnormal[0]["异常类型"] == "物理极性反转/工装异常"
        assert "正向区(P)极性不符" in abnormal[0]["原始错误信息"]
        assert abnormal[1]["异常类型"] == "物理极性反转/工装异常"
        assert "负向区(N)极性不符" in abnormal[1]["原始错误信息"]

    def test_organize_directories_daily_layout(self, tmp_path):
        """需求 13 验证：Normal_Lot 与 Rework_Lot 文件夹统一放置在同日文件夹 daily_dir 下，而非与日目录并列"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        dirs = consolidator.organize_directories(date_str="2026-09-11", lot_id="LOT1", centrifuge_id="Centrifuge1")

        daily_dir = dirs["daily_dir"]
        assert daily_dir.endswith(os.path.join("2026", "09", "11"))
        # 验证 normal_lot_root 和 rework_lot_root 是 daily_dir 的子目录
        assert dirs["normal_lot_root"] == os.path.join(daily_dir, "Normal_Lot")
        assert dirs["rework_lot_root"] == os.path.join(daily_dir, "Rework_Lot")
        assert dirs["normal_lot_dir"] == os.path.join(daily_dir, "Normal_Lot", "LOT1")
        assert dirs["rework_lot_dir"] == os.path.join(daily_dir, "Rework_Lot", "LOT1")

    def test_export_axis_processed_data1_and_idcheck(self, tmp_path):
        """需求 11 验证：首测处理后输出 ProcessedData1 与 IdCheck 两份 CSV 文件，格式严格对齐规范"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        lot_dir = os.path.join(str(tmp_path), "test_lot")

        # 模拟 slot 0 和 slot 1
        parsed_slots = {
            0: {
                "is_valid": True,
                "device_code_11": "00030020001",
                "uid_32": "UID_HEX_001",
                "cfg29_val": 0xCF62,
                "cfg28_val": 0x9028,
                "cfg27_val": 0x3027,
                "芯片器件码": "CF6290283027",
                "生产日期_真实日期": "2026-09-11",
            },
            1: {
                "is_valid": True,
                "device_code_11": "00030020002",
                "uid_32": "UID_HEX_002",
                "cfg29_val": 0x1111,
                "cfg28_val": 0x2222,
                "cfg27_val": 0x3333,
                "芯片器件码": "111122223333",
                "生产日期_真实日期": "2026-09-11",
            }
        }
        series_map = {
            0: [320.0, 321.0, 322.0],
            1: [315.0, 316.0],
        }
        paired_neg_series = {
            0: [-320.0, -321.0, -322.0],
            1: [-315.0, -316.0],
        }

        # 1. 完整双向数据 (+160g 与 -160g)
        files = consolidator.export_axis_processed_data1_and_idcheck(
            lot_dir=lot_dir,
            timestamp="20260911_120000",
            axis="Axis1",
            parsed_slots=parsed_slots,
            series_map=series_map,
            paired_neg_series_map=paired_neg_series,
            centrifuge_id="Centrifuge1"
        )

        assert os.path.exists(files["id_check"])
        assert os.path.exists(files["proc1"])

        # 检查 IdCheck 格式 (含全表居左文本保护与完整32位Hex_UID防科学计数法保护)
        df_id = pd.read_csv(files["id_check"], dtype=str)
        assert "芯片器件码" in df_id.columns
        assert "CF6290283027" in df_id["芯片器件码"].str.strip().values
        assert "111122223333" in df_id["芯片器件码"].str.strip().values

        # 检查 ProcessedData1 表头与数据 (10进制加速度)
        df_proc = pd.read_csv(files["proc1"])
        expected_cols = [
            "CF6290283027_+160g", "CF6290283027_-160g",
            "111122223333_+160g", "111122223333_-160g"
        ]
        assert list(df_proc.columns) == expected_cols
        assert int(df_proc["CF6290283027_+160g"].iloc[0]) == 320

        # 2. 负向数据缺失兼容性测试 (只保留 +160g)
        files_pos_only = consolidator.export_axis_processed_data1_and_idcheck(
            lot_dir=lot_dir,
            timestamp="20260911_120001",
            axis="Axis1",
            parsed_slots=parsed_slots,
            series_map=series_map,
            paired_neg_series_map=None,
            centrifuge_id="Centrifuge1"
        )
        df_pos_only = pd.read_csv(files_pos_only["proc1"])
        assert list(df_pos_only.columns) == ["CF6290283027_+160g", "111122223333_+160g"]

    def test_daily_yield_breakpoint_persistence(self, tmp_path):
        """需求 11 验证：当日良率统计（只计 Pass 和 Fail，排除复测），断点保存并在多批次后正确累加"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        daily_dir = os.path.join(str(tmp_path), "2026", "09", "11")

        # 批次 1: 18 Pass, 2 Fail
        res1 = consolidator.record_batch_yield(daily_dir, lot_id="LOT1", batch_pass=18, batch_fail=2, date_str="2026-09-11")
        assert res1["total_pass"] == 18
        assert res1["total_fail"] == 2
        assert res1["yield_rate"] == 90.0
        assert os.path.exists(res1["file_path"])

        # 批次 2: 20 Pass, 0 Fail
        res2 = consolidator.record_batch_yield(daily_dir, lot_id="LOT2", batch_pass=20, batch_fail=0, date_str="2026-09-11")
        assert res2["total_pass"] == 38
        assert res2["total_fail"] == 2
        assert res2["yield_rate"] == 95.0

        # 从断点文件重新加载验证
        loaded = consolidator.load_daily_yield(daily_dir, date_str="2026-09-11")
        assert loaded["total_pass"] == 38
        assert loaded["total_fail"] == 2
        assert loaded["yield_rate"] == 95.0
        assert loaded["batches"] == 2

        # 修改16-第4项: 同批次 LOT1 重复点击合流标定必须覆盖而非重复累加 (杜绝首批出现 Pass36/Fail21)
        res_repeat = consolidator.record_batch_yield(daily_dir, lot_id="LOT1", batch_pass=19, batch_fail=1, date_str="2026-09-11")
        assert res_repeat["total_pass"] == 39  # LOT2(20) + 最新LOT1(19)
        assert res_repeat["total_fail"] == 1   # LOT2(0) + 最新LOT1(1)
        assert res_repeat["batches"] == 2

        # 兼容历史已被污染的重复 LOT CSV (如 3 条重复 LOT1 行)，load_daily_yield 自动按 LOT 去重仅保留最新一次
        legacy_dir = os.path.join(str(tmp_path), "2026", "11", "24")
        os.makedirs(legacy_dir, exist_ok=True)
        legacy_csv = os.path.join(legacy_dir, "Daily_Yield_Stats_20261124.csv")
        pd.DataFrame([
            {"记录时间": "2026-11-24 10:00:00", "批次LOT": "LOT1", "本批Pass": 12, "本批Fail": 7, "累计Pass": 12, "累计Fail": 7, "当日综合良率": "63.2%"},
            {"记录时间": "2026-11-24 10:05:00", "批次LOT": "LOT1", "本批Pass": 12, "本批Fail": 7, "累计Pass": 24, "累计Fail": 14, "当日综合良率": "63.2%"},
            {"记录时间": "2026-11-24 10:10:00", "批次LOT": "LOT1", "本批Pass": 12, "本批Fail": 7, "累计Pass": 36, "累计Fail": 21, "当日综合良率": "63.2%"},
        ]).to_csv(legacy_csv, index=False, encoding="utf-8-sig")
        deduped = consolidator.load_daily_yield(legacy_dir, date_str="2026-11-24")
        assert deduped["total_pass"] == 12
        assert deduped["total_fail"] == 7
        assert deduped["batches"] == 1

    def test_keep_only_latest_file_per_lot(self, tmp_path):
        """需求 13 验证：Normal_List 与标定等文件每次生成只保留最新一个文件，自动清理同批次历史旧文件"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        dirs = consolidator.organize_directories(date_str="2026-09-11", lot_id="LOT1", centrifuge_id="Centrifuge1")

        sample_normal = [{
            "工位": 0, "LOT编号": "LOT1", "供电板编号": 1, "通道编号": 1, "芯片器件码": "CODE1",
            "Axis1_Mean": 850.0, "Axis2_Mean": 850.0, "检验结论": "Normal", "工装类别": "P"
        }]

        # 第一次导出 (时间戳 1)
        consolidator.export_tri_lists(
            export_dir=dirs["normal_lot_dir"],
            timestamp="20260911_100000",
            normal_list=sample_normal,
            rework_list=[],
            abnormal_list=[],
            lot_id="LOT1"
        )
        files1 = [f for f in os.listdir(dirs["normal_lot_dir"]) if f.endswith(".csv")]
        assert len(files1) == 3
        assert any("20260911_100000" in f for f in files1)

        # 第二次导出同一批次 (时间戳 2)
        consolidator.export_tri_lists(
            export_dir=dirs["normal_lot_dir"],
            timestamp="20260911_110000",
            normal_list=sample_normal,
            rework_list=[],
            abnormal_list=[],
            lot_id="LOT1"
        )
        files2 = [f for f in os.listdir(dirs["normal_lot_dir"]) if f.endswith(".csv")]
        # 必须只保留最新版本 (3份清单每份各1个)，旧时间戳全部被清除
        assert len(files2) == 3
        assert all("20260911_110000" in f for f in files2)
        assert not any("20260911_100000" in f for f in files2)

    def test_pair_dual_axis_and_export_process_artifacts(self, tmp_path):
        """验证双轴智能合流配对 (含跨槽位器件码合流与无 0x1XX 帧兼容) 及完整合并过程文件产出"""
        import numpy as np
        from processor.centrifuge_processor import CentrifugeProcessor

        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        cent_proc = CentrifugeProcessor(steady_points_max=0)

        def make_4step(sign: float):
            pts = [0.0] * 40
            for v in [25.0, 50.0, 75.0, 100.0]:
                pts.extend(np.linspace(pts[-1], sign * v, 10).tolist())
                pts.extend([sign * v] * 60)
            pts.extend(np.linspace(sign * 100.0, 0.0, 30).tolist())
            pts.extend([0.0] * 30)
            return pts

        # 场景 1: Slot 0 芯片 00030020001 在 Axis2 移动到了 Slot 1 (跨槽位合流)
        # 场景 2: Slot 12 无 0x1XX ID 帧但有 0x25C 动态波形 (不能被静默丢弃)
        ax1_slots = {
            0: {"is_valid": True, "device_code_11": "00030020001", "uid_32": "UID1", "status_msg": "正常"},
        }
        ax2_slots = {
            1: {"is_valid": True, "device_code_11": "00030020001", "uid_32": "UID1", "status_msg": "正常"},
        }
        series1 = {0: make_4step(-1.0), 12: make_4step(+1.0)}
        series2 = {1: make_4step(+1.0), 12: make_4step(-1.0)}

        paired = consolidator.pair_dual_axis_slots(ax1_slots, ax2_slots, series1, series2, lot_id="LOT1")
        assert len(paired) == 2

        rec_chip1 = next(r for r in paired if r["device_code_11"] == "00030020001")
        assert rec_chip1["slot_index"] == 0
        assert rec_chip1["axis2_slot_index"] == 1
        assert len(rec_chip1["series_axis1"]) > 0 and len(rec_chip1["series_axis2"]) > 0

        rec_ch12 = next(r for r in paired if r["slot_index"] == 12)
        assert rec_ch12["missing_id_frame"] is True
        assert rec_ch12["device_code_11"] == "CH_B3S1"

        # 导出双轴合流过程文件与过程图
        lot_dir = os.path.join(str(tmp_path), "LOT1")
        artifacts = consolidator.export_dual_axis_process_artifacts(
            lot_dir=lot_dir,
            timestamp="20261124_103000",
            lot_id="LOT1",
            paired_records=paired,
            cent_processor=cent_proc,
            centrifuge_id="Centrifuge1",
            fixed_step_g=40.0,
            generate_plots=True,
        )

        assert os.path.exists(artifacts["merged_raw_csv"])
        assert os.path.exists(artifacts["merged_staircase_csv"])
        assert os.path.exists(artifacts["dual_axis_summary_csv"])
        assert artifacts["overview_png"] and os.path.exists(artifacts["overview_png"])
        assert len(artifacts["plot_files"]) >= 5  # 2 chips x (waveform+staircase+fitting) + overview

        df_raw = pd.read_csv(artifacts["merged_raw_csv"])
        assert "Point_Index" in df_raw.columns
        assert len(df_raw) == len(series1[0]) + len(series2[1])

        df_sum = pd.read_csv(artifacts["dual_axis_summary_csv"])
        assert len(df_sum) == 2
        assert int(df_sum.iloc[0]["Axis1_台阶数"]) == 4
        assert int(df_sum.iloc[0]["Axis2_台阶数"]) == 4

    def test_export_per_chip_register_configs(self, tmp_path):
        """验证每颗标定通过的芯片单独生成大写 6 字节标度因数 + 3D F1 寄存器配置 TXT 及汇总 CSV (16-bit FOC 公式)"""
        cal_proc = CalibrationProcessor(scale_factor=1.5, span_min=100.0, span_max=3600.0)
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        devices = [
            {
                "device_code_11": "000035810005",
                "uid_32": "UID001",
                "board_id": 3,
                "sensor_id": 1,
                "fixture_type": "P",
                "is_valid": True,
                "Axis1_Mean": 96.0,
                "Axis2_Mean": -96.0,
                "Axis1_Zero": 0.0,
                "Axis2_Zero": 0.0,
            },
        ]
        normal, _, _ = consolidator.classify_devices(devices, calibration_processor=cal_proc)
        assert len(normal) == 1
        assert normal[0]["Reg_5b"] == "59"
        assert normal[0]["Reg_5a"] == "A3"
        assert normal[0]["Reg_58"] == "C8"
        assert normal[0]["Reg_57"] == "69"
        assert normal[0]["Reg_55"] == "00"
        assert normal[0]["Reg_54"] == "00"
        assert normal[0]["Reg_3d"] == "D1"
        assert normal[0]["Reg_64"] == "03"
        assert normal[0]["Reg_5e"] == "07"
        assert normal[0]["Reg_33"] == "10"

        lot_dir = os.path.join(str(tmp_path), "LOT1")
        reg_art = consolidator.export_per_chip_register_configs(
            lot_dir=lot_dir,
            timestamp="20261124_110000",
            lot_id="LOT1",
            normal_list=normal,
            calibration_processor=cal_proc,
        )
        assert len(reg_art["chip_files"]) == 1
        assert os.path.basename(reg_art["chip_files"][0]) == "000035810005-calibration-data.txt"
        assert os.path.exists(reg_art["chip_files"][0])
        assert os.path.exists(reg_art["summary_csv"])
        txt_content = open(reg_art["chip_files"][0], "r", encoding="utf-8").read()
        assert "5B 59\n5A A3\n58 C8\n57 69\n55 00\n54 00\n" in txt_content
        assert "3D D1\n" in txt_content
        assert "64 03\n63 E8\n" in txt_content
        assert "33 10\n69 -5 >=10\n" in txt_content
        # 验证汇总 CSV 中 000035810005 带 \t 防 Excel 吞高位 0 保护
        raw_csv = open(reg_art["summary_csv"], "r", encoding="utf-8-sig").read()
        assert "\t000035810005" in raw_csv

    def test_export_axis_idcheck_only(self, tmp_path):
        """修改16-第2项: 独立 ID Check 仅导出 IdCheck 文件，有器件则 Valid，空载则 Empty，不生成 ProcessedData1"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        lot_dir = os.path.join(str(tmp_path), "LOT_ID")
        parsed_slots = {
            0: {
                "is_valid": True,
                "device_code_11": "000035840054",
                "芯片器件码": "000035840054",
                "uid_32": "42000037358400540000000000000000",
                "生产日期_真实日期": "2026-11-26",
            },
            1: {"is_valid": False, "status_msg": "空载通道 (无器件)"},
            2: {"is_valid": False, "status_msg": "CRC校验失败"},
        }
        id_csv = consolidator.export_axis_idcheck_only(
            lot_dir=lot_dir,
            timestamp="20261127_090000",
            axis="Axis1",
            parsed_slots=parsed_slots,
            centrifuge_id="Centrifuge1",
        )
        assert os.path.exists(id_csv)
        raw_id_text = open(id_csv, "r", encoding="utf-8-sig").read()
        # 修改16 261201-第1项: 完整32位全数字Hex_UID(非0开头)与数值/日期均须带 \t 防科学计数法与居左显示
        assert "\t42000037358400540000000000000000" in raw_id_text
        assert "\t000035840054" in raw_id_text
        assert "\t2026-11-26" in raw_id_text
        df = pd.read_csv(id_csv, dtype=str)
        assert len(df) == 24
        assert df.loc[df["工位"].str.strip() == "0", "状态"].iloc[0].strip() == "Valid"
        assert df.loc[df["工位"].str.strip() == "1", "状态"].iloc[0].strip() == "Empty"
        assert "Error" in df.loc[df["工位"].str.strip() == "2", "状态"].iloc[0]
        # 确认未生成 ProcessedData1 文件
        assert not any("ProcessedData1" in fn for fn in os.listdir(lot_dir))

    def test_pair_processed_data2_files_with_manual_edits(self, tmp_path):
        """修复问题13: 双轴合流支持直接读取人工修改后的 ProcessedData2_Axis1 和 ProcessedData2_Axis2 并正确分流/生成寄存器"""
        cal_proc = CalibrationProcessor(scale_factor=1.5, span_min=200.0, span_max=3600.0)
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        # 构造 ProcessedData2_Axis1 与 ProcessedData2_Axis2 (模拟单轴解析落盘后人工在 Excel 中修改)
        # 芯片1 (B3-S1, P区): 人工修正峰值均值 (+105.0 / -105.0)，原 Fail 被人工改回 Passed
        # 芯片2 (B3-S2, P区): 人工将 Axis2 标为 Fail (触发进入 Abnormal 清单)
        # 芯片3 (B3-S3, P区): 缺失 Axis2 行 (触发进入 Rework 清单)
        p2_a1_path = tmp_path / "CrashSensor_Centrifuge1_ProcessedData2_Axis1_20261125_100000.csv"
        p2_a2_path = tmp_path / "CrashSensor_Centrifuge1_ProcessedData2_Axis2_20261125_100500.csv"

        df_a1 = pd.DataFrame([
            {
                "工位": 12, "板号": 3, "通道": 1, "工装类别": "P",
                # 模拟 Excel 吞掉前导零 (000035810005 -> 35810005)，系统必须自动补回 12 位 000035810005
                "芯片编号_HEX": "35810005", "完整32位Hex_UID": "UID_001",
                "点数": 110000, "识别台阶数": 3,
                "零位均值_LSB": 0.2, "峰值平台均值_LSB": 105.0,
                "各台阶均值_LSB": "26.0 | 52.5 | 78.8 | 105.0",
                "忽略错误码点数": 0, "有效最大跳变_LSB": 2.0,
                # 模拟人工将 Fail 改为 Pass 但未清空旧异常原因 -> 检测到 pass 即可正常输出标定文件
                "状态": "Pass", "异常原因": "中段异常骤降(75.0 -> 0.0 LSB)",
            },
            {
                "工位": 13, "板号": 3, "通道": 2, "工装类别": "P",
                "芯片编号_HEX": "00003581000B", "完整32位Hex_UID": "UID_002",
                "点数": 110000, "识别台阶数": 4,
                "零位均值_LSB": 0.1, "峰值平台均值_LSB": 96.0,
                "各台阶均值_LSB": "24.0 | 48.0 | 72.0 | 96.0",
                "忽略错误码点数": 0, "有效最大跳变_LSB": 2.0,
                "状态": "Passed", "异常原因": "",
            },
            {
                "工位": 14, "板号": 3, "通道": 3, "工装类别": "P",
                "芯片编号_HEX": "00003581000C", "完整32位Hex_UID": "UID_003",
                "点数": 110000, "识别台阶数": 4,
                "零位均值_LSB": 0.0, "峰值平台均值_LSB": 98.0,
                "各台阶均值_LSB": "24.5 | 49.0 | 73.5 | 98.0",
                "忽略错误码点数": 0, "有效最大跳变_LSB": 2.0,
                "状态": "Passed", "异常原因": "",
            },
        ])
        df_a2 = pd.DataFrame([
            {
                "工位": 12, "板号": 3, "通道": 1, "工装类别": "P",
                "芯片编号_HEX": "35810005", "完整32位Hex_UID": "UID_001",
                "点数": 110000, "识别台阶数": 4,
                "零位均值_LSB": -0.1, "峰值平台均值_LSB": -105.0,
                "各台阶均值_LSB": "-26.0 | -52.5 | -78.8 | -105.0",
                "忽略错误码点数": 0, "有效最大跳变_LSB": 2.0,
                "状态": "pass", "异常原因": "",
            },
            {
                "工位": 13, "板号": 3, "通道": 2, "工装类别": "P",
                "芯片编号_HEX": "00003581000B", "完整32位Hex_UID": "UID_002",
                "点数": 110000, "识别台阶数": 3,
                "零位均值_LSB": 0.0, "峰值平台均值_LSB": -72.0,
                "各台阶均值_LSB": "-24.0 | -48.0 | -72.0",
                "忽略错误码点数": 0, "有效最大跳变_LSB": 2.0,
                "状态": "Fail", "异常原因": "中段异常骤降(75.0 -> 0.0 LSB)",
            },
        ])
        df_a1.to_csv(p2_a1_path, index=False, encoding="utf-8-sig")
        # 模拟中文 Windows Excel 手动修改保存后的 GBK / GB18030 编码 CSV
        df_a2.to_csv(p2_a2_path, index=False, encoding="gbk")

        assert consolidator.is_processed_data2_csv(str(p2_a1_path)) is True
        assert consolidator.is_processed_data2_csv(str(p2_a2_path)) is True

        paired, summary_rows = consolidator.pair_processed_data2_files(str(p2_a1_path), str(p2_a2_path), lot_id="LOT13")
        assert len(paired) == 3
        assert len(summary_rows) == 3

        normal, rework, abnormal = consolidator.classify_devices(paired, calibration_processor=cal_proc)
        assert len(normal) == 1
        assert normal[0]["芯片编号_HEX"] == "000035810005"
        assert abs(float(normal[0]["Axis1_均值"]) - 105.0) < 0.01
        assert abs(float(normal[0]["Axis2_均值"]) - (-105.0)) < 0.01

        assert len(rework) == 1
        assert rework[0]["芯片编号_HEX"] == "00003581000C"
        assert rework[0]["缺失轴向"] == "Axis2"

        # Fail 芯片归类为“单轴数据未Pass”，严禁反复报“通信或链路异常 - 中段异常骤降”
        assert len(abnormal) == 1
        assert abnormal[0]["芯片编号_HEX"] == "00003581000B"
        assert abnormal[0]["异常类型"] == "单轴数据未Pass"
        assert "中段异常骤降" not in abnormal[0]["原始错误信息"]

        # 验证基于人工修正后的 ProcessedData2 正常输出 12 位补零规范命名的独立寄存器 TXT
        reg_art = consolidator.export_per_chip_register_configs(
            lot_dir=str(tmp_path / "LOT13"),
            timestamp="20261125_101000",
            lot_id="LOT13",
            normal_list=normal,
            calibration_processor=cal_proc,
        )
        assert len(reg_art["chip_files"]) == 1
        assert os.path.basename(reg_art["chip_files"][0]) == "000035810005-calibration-data.txt"
        assert os.path.exists(reg_art["chip_files"][0])

    def test_lot_cache_persistence_and_recovery(self, tmp_path):
        """验证 LOT 批次号缓存持久化与断点恢复判定：重启不重置回 1，跨日自动归 1"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        # 1. 全新日期默认从 1 开始
        assert consolidator.load_cached_lot(date_str="2026-12-01") == 1

        # 2. 缓存 LOT=3 后重新加载仍为 3 (模拟重启程序)
        consolidator.save_cached_lot(3, date_str="2026-12-01")
        assert consolidator.load_cached_lot(date_str="2026-12-01") == 3

        # 3. 即使缓存文件被删除，若当日 Daily_Yield_Stats 已合流完成 LOT4，自动推进到 5
        dirs4 = consolidator.organize_directories(date_str="2026-12-01", lot_id="LOT4", centrifuge_id="Centrifuge1")
        consolidator.record_batch_yield(dirs4["daily_dir"], lot_id="LOT4", batch_pass=20, batch_fail=2, date_str="2026-12-01")
        os.remove(consolidator.get_lot_cache_path())
        assert consolidator.load_cached_lot(date_str="2026-12-01") == 5

        # 4. 若当日存在尚未合流的非空 LOT6 目录，断点续测保持在 6
        dirs6 = consolidator.organize_directories(date_str="2026-12-01", lot_id="LOT6", centrifuge_id="Centrifuge1")
        with open(os.path.join(dirs6["normal_lot_dir"], "raw.csv"), "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n")
        assert consolidator.load_cached_lot(date_str="2026-12-01") == 6

        # 5. 新的一天独立计数，自动从 1 开始
        assert consolidator.load_cached_lot(date_str="2026-12-02") == 1

    def test_single_axis_export_step_only_pass(self, tmp_path):
        """验证单轴数据解析导出 ProcessedData2 采用独立“有台阶即可 Pass”判定，不与严格双台阶/合流标定混淆"""
        import numpy as np
        from processor.centrifuge_processor import CentrifugeProcessor

        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        # 严格 2 台阶处理器 (80/160g)
        cent_proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        # Slot 0: 仅 1 个明显台阶 (在严格 2 台阶下 is_fault=True，但单轴数据解析“有台阶即可”必须判 Passed)
        sig_1step = np.concatenate([
            np.zeros(200),
            np.linspace(0.0, 100.0, 50),
            np.full(400, 100.0),
            np.linspace(100.0, 0.0, 100),
            np.zeros(200),
        ]).tolist()
        # Slot 1: 纯 0g 无任何台阶 -> 单轴数据解析必须判 Fail (未检测到有效加速度台阶)
        sig_0step = np.zeros(950).tolist()

        parsed_slots = {
            0: {"is_valid": True, "device_code_11": "000035810005", "芯片器件码": "000035810005", "uid_32": "UID1"},
            1: {"is_valid": True, "device_code_11": "000035810006", "芯片器件码": "000035810006", "uid_32": "UID2"},
        }
        artifacts = consolidator.export_axis_process_artifacts(
            lot_dir=str(tmp_path / "LOT_STEP"),
            timestamp="20261201_120000",
            axis="Axis1",
            parsed_slots=parsed_slots,
            series_map={0: sig_1step, 1: sig_0step},
            cent_processor=cent_proc,
            centrifuge_id="Centrifuge1",
            generate_plots=False,
            step_only_pass=True,
        )
        df = pd.read_csv(artifacts["proc2"], dtype=str)
        st_slot0 = df.loc[df["工位"].str.strip() == "0", "状态"].iloc[0].strip()
        st_slot1 = df.loc[df["工位"].str.strip() == "1", "状态"].iloc[0].strip()
        assert st_slot0 == "Passed", f"有台阶通道单轴解析应为 Passed，实际 {st_slot0}"
        assert st_slot1 == "Fail", f"无台阶通道单轴解析应为 Fail，实际 {st_slot1}"

    def test_c1_peak_80_130_gate_and_two_pass_pairing_with_axis2_position(self, tmp_path):
        """验证: (1) C1 峰值平台均值_LSB [80, 130] 范围门禁(仅C1生效); (2) 双轴都有000035840065绝不因槽位抢占误报缺失; (3) 合流摆放按Axis2位置"""
        import numpy as np
        from processor.centrifuge_processor import CentrifugeProcessor

        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))
        cent_proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        def make_2step(peak: float):
            return np.round(np.concatenate([
                np.zeros(400),
                np.linspace(0.0, peak * 0.5, 400),
                np.full(1000, peak * 0.5),
                np.linspace(peak * 0.5, peak, 400),
                np.full(1000, peak),
                np.linspace(peak, 0.0, 2000),
                np.zeros(400),
            ])).tolist()

        parsed_slots = {
            0: {"is_valid": True, "device_code_11": "000035840065", "芯片器件码": "000035840065", "uid_32": "UID65"},
            1: {"is_valid": True, "device_code_11": "000035840066", "芯片器件码": "000035840066", "uid_32": "UID66"},
            2: {"is_valid": True, "device_code_11": "000035840067", "芯片器件码": "000035840067", "uid_32": "UID67"},
        }
        series_map = {
            0: make_2step(-101.0),  # |-101| 在 [80, 130] -> C1 Pass
            1: make_2step(-72.0),   # |-72| < 80 -> C1 Fail
            2: make_2step(-145.0),  # |-145| > 130 -> C1 Fail, 但 C2 (无此门禁) Pass
        }
        art_c1 = consolidator.export_axis_process_artifacts(
            lot_dir=str(tmp_path / "C1_GATE"),
            timestamp="20261201_150000",
            axis="Axis1",
            parsed_slots=parsed_slots,
            series_map=series_map,
            cent_processor=cent_proc,
            centrifuge_id="Centrifuge1",
            generate_plots=False,
            step_only_pass=False,
            peak_abs_range=(80.0, 130.0),
        )
        df_c1 = pd.read_csv(art_c1["proc2"], dtype=str)
        assert df_c1.loc[df_c1["工位"].str.strip() == "0", "状态"].iloc[0].strip() == "Passed"
        assert df_c1.loc[df_c1["工位"].str.strip() == "1", "状态"].iloc[0].strip() == "Fail"
        assert "峰值平台均值超限" in df_c1.loc[df_c1["工位"].str.strip() == "1", "异常原因"].iloc[0]
        assert df_c1.loc[df_c1["工位"].str.strip() == "2", "状态"].iloc[0].strip() == "Fail"

        # 验证 C2 不受 [80, 130] 门禁限制
        art_c2 = consolidator.export_axis_process_artifacts(
            lot_dir=str(tmp_path / "C2_NO_GATE"),
            timestamp="20261201_150000",
            axis="Axis1",
            parsed_slots={2: parsed_slots[2]},
            series_map={2: series_map[2]},
            cent_processor=cent_proc,
            centrifuge_id="Centrifuge2",
            generate_plots=False,
            step_only_pass=True,
            peak_abs_range=None,
        )
        df_c2 = pd.read_csv(art_c2["proc2"], dtype=str)
        assert df_c2.loc[df_c2["工位"].str.strip() == "2", "状态"].iloc[0].strip() == "Passed"

        # 验证两阶段配对防槽位抢占 + 右图按 Axis2 位置摆放:
        # Axis1: Slot 0 有另一个缺轴器件 000035840099，Slot 10 (B2-S5) 有 000035840065
        # Axis2: Slot 0 (B1-S1) 有 000035840065 (翻转移动到了 Slot 0!)
        p2_a1 = tmp_path / "p2_a1.csv"
        p2_a2 = tmp_path / "p2_a2.csv"
        pd.DataFrame([
            {"工位": 0, "供电板编号": 1, "通道编号": 1, "工装类别": "N", "芯片编号_HEX": "000035840099", "峰值平台均值_LSB": -100.0, "状态": "Passed"},
            {"工位": 10, "供电板编号": 2, "通道编号": 5, "工装类别": "N", "芯片编号_HEX": "000035840065", "峰值平台均值_LSB": -101.0, "状态": "Passed"},
        ]).to_csv(p2_a1, index=False, encoding="utf-8-sig")
        pd.DataFrame([
            {"工位": 0, "供电板编号": 1, "通道编号": 1, "工装类别": "N", "芯片编号_HEX": "000035840065", "峰值平台均值_LSB": 101.0, "状态": "Passed"},
        ]).to_csv(p2_a2, index=False, encoding="utf-8-sig")

        paired, _ = consolidator.pair_processed_data2_files(str(p2_a1), str(p2_a2), lot_id="LOT6")
        rec_65 = next(r for r in paired if r["device_code_11"] == "000035840065")
        # 必须双轴齐全 (绝不误报缺失)，且位置按 Axis2 (B1-S1 / Slot 0) 摆放!
        assert rec_65["Axis1_Mean"] == -101.0
        assert rec_65["Axis2_Mean"] == 101.0
        assert rec_65["board_id"] == 1 and rec_65["sensor_id"] == 1 and rec_65["slot_index"] == 0

        # 验证严禁同槽位兜底: 两轴同槽位均无有效器件ID (CH_B3S1) 绝不合并，直接判 Fail!
        p2_noid1 = tmp_path / "p2_noid1.csv"
        p2_noid2 = tmp_path / "p2_noid2.csv"
        pd.DataFrame([
            {"工位": 12, "供电板编号": 3, "通道编号": 1, "工装类别": "P", "芯片编号_HEX": "CH_B3S1", "峰值平台均值_LSB": 100.0, "状态": "Passed"},
        ]).to_csv(p2_noid1, index=False, encoding="utf-8-sig")
        pd.DataFrame([
            {"工位": 12, "供电板编号": 3, "通道编号": 1, "工装类别": "P", "芯片编号_HEX": "CH_B3S1", "峰值平台均值_LSB": -100.0, "状态": "Passed"},
        ]).to_csv(p2_noid2, index=False, encoding="utf-8-sig")
        paired_noid, _ = consolidator.pair_processed_data2_files(str(p2_noid1), str(p2_noid2), lot_id="LOT6")
        assert len(paired_noid) == 2
        assert all(r["is_valid"] is False for r in paired_noid)

    def test_chip_id_yield_master_dedup_and_rework_update(self, tmp_path):
        """修改18-第2项: 按芯片编号去重判定 Pass/Fail 总表，首次 Fail 复测 Pass 后更新为最新日期 Pass，绝不重复计数"""
        consolidator = ResultConsolidator(base_output_dir=str(tmp_path))

        # Day 1 LOT1: 000035810001 Pass, 000035810002 Fail
        s1 = consolidator.upsert_chip_yield_records(
            [
                {"chip_code": "35810001", "status": "Pass", "reason": "-"},
                {"chip_code": "000035810002", "status": "Fail", "reason": "缺轴待复测"},
            ],
            date_str="2026-12-01",
            lot_id="LOT1",
        )
        assert s1["has_master"] is True
        assert s1["today_pass"] == 1 and s1["today_fail"] == 1
        assert s1["all_pass"] == 1 and s1["all_fail"] == 1

        # Day 2 Rework: 000035810002 复测 Pass -> 总表中该芯片由 Fail 翻转为 Pass 且日期更新为 2026-12-02
        s2 = consolidator.upsert_chip_yield_records(
            [{"chip_code": "000035810002", "status": "Pass", "reason": "-"}],
            date_str="2026-12-02",
            lot_id="LOT1_Rework",
        )
        assert s2["all_pass"] == 2 and s2["all_fail"] == 0
        assert s2["today_pass"] == 1 and s2["today_fail"] == 0

        # 回看 Day 1: 仅剩 000035810001 留在 Day 1 (1 Pass, 0 Fail)，历史 Fail 已被最新复测结果覆盖消减
        s_day1 = consolidator.load_chip_yield_stats(date_str="2026-12-01")
        assert s_day1["today_pass"] == 1 and s_day1["today_fail"] == 0
        assert s_day1["all_pass"] == 2 and s_day1["all_fail"] == 0




