"""
CalibrationProcessor 单元测试用例集
对应 TC-CALC-001, TC-CALC-002, TC-SPAN-001, TC-SPAN-002, TC-MTP-001, TC-MTP-002
"""

import os
import sys
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data_processor")))

from processor.calibration_processor import CalibrationProcessor, SpanGateError


class TestCalibrationProcessor:
    """测试标定计算核心算法、Span 门禁与 MTP 模板定位替换"""

    def test_calculate_adj_normal(self):
        """TC-CALC-001 & TC-SPAN-001: 正常输入标定计算与 1.5 倍量程折算"""
        processor = CalibrationProcessor(
            scale_factor=1.5,
            const_numerator=961 * (2 ** 20),
            span_min=600.0,
            span_max=3600.0
        )
        # 输入: +160g 读数 850.0, -160g 读数 -850.0
        # pos_240g = 1275.0, neg_240g = -1275.0
        # span = 1275 - (-1275) = 2550.0
        # diff = 2551.0
        # calc = 961 * 1048576 / 2551.0 = 1007681536 / 2551.0 = 395014.32...
        # 截断在 16-bit 最大 65535
        adj_dec, adj_hex, span = processor.calculate_adj(850.0, -850.0)

        assert span == 2550.0
        assert adj_dec == 65535
        assert adj_hex == "FFFF"

    def test_calculate_adj_within_16bit_range(self):
        """测试在 16-bit 范围内的真实物理读数"""
        processor = CalibrationProcessor(
            scale_factor=1.5,
            const_numerator=961 * (2 ** 20),
            span_min=600.0,
            span_max=50000.0
        )
        # 假设跨度等效为 25000: diff = 25001 -> 1007681536 / 25001 = 40305 -> 0x9D71
        # pos_160g = 8333.333333333334, neg_160g = -8333.333333333334
        pos_160g = 25000.0 / (2 * 1.5)
        neg_160g = -pos_160g
        adj_dec, adj_hex, span = processor.calculate_adj(pos_160g, neg_160g)

        assert round(span) == 25000
        assert adj_dec == round(1007681536 / 25001)
        assert adj_hex == f"{adj_dec:04X}"

    def test_span_gate_protection(self):
        """TC-SPAN-002 & TC-CALC-002: Span 门禁异常拦截 (防除零/极小值溢出)"""
        processor = CalibrationProcessor(span_min=600.0, span_max=3600.0)

        # 异常 1: 读数接近 0 (断路/未连接)，跨度仅为 30 < 600
        with pytest.raises(SpanGateError) as exc_info:
            processor.calculate_adj(10.0, -10.0)
        assert "Span 门禁触发" in str(exc_info.value)

        # 异常 2: 负向读数误用绝对值，导致 span 约为 0
        with pytest.raises(SpanGateError):
            processor.calculate_adj(850.0, 840.0)

        # 异常 3: 读数严重飞出超上限
        with pytest.raises(SpanGateError):
            processor.calculate_adj(3000.0, -3000.0)

    def test_cfg22_trim_enable_bit(self):
        """TC-MTP-002: 测试 CFG22 寄存器第 13 位置位 1 (TRIM 使能)"""
        processor = CalibrationProcessor()

        # 初始未标定 (0x0000) -> 置位后应为 0x2000 (1 << 13 = 8192 = 0x2000)
        new_cfg = processor.set_cfg22_trim_enable(0x0000)
        assert new_cfg == 0x2000

        # 原已有低位配置 (0x0015) -> 置位后应为 0x2015
        new_cfg2 = processor.set_cfg22_trim_enable(0x0015)
        assert new_cfg2 == 0x2015

        # 原本已开启 (0x2015) -> 置位后保持 0x2015
        assert processor.set_cfg22_trim_enable(0x2015) == 0x2015

    def test_mtp_template_replacement(self, tmp_path):
        """TC-MTP-001: 校验 MTP 模板文本定位替换 6 处地址及 CFG22<13> 置位"""
        processor = CalibrationProcessor()

        sample_template = """// MTP Configuration File Before Calibration
REG_ADJ_MIN  5b 5a  DATA: 16h0
REG_ADJ_MAX  58 57  DATA: 16h0
REG_ADJ_MAXH 55 54  DATA: 16h3c10
CTRL_REG     CFG22  VAL: 16h0010
OTHER_REG    31 30  DATA: 16h0001
"""
        template_file = tmp_path / "sample_before.txt"
        output_file = tmp_path / "sample_after.txt"

        template_file.write_text(sample_template, encoding="utf-8")

        success = processor.process_mtp_template(str(template_file), str(output_file), "3C2A")
        assert success

        updated_text = output_file.read_text(encoding="utf-8")

        # 验证 5b 5a, 58 57, 55 54 替换为了 16h3C2A
        assert "5b 5a  DATA: 16h3C2A" in updated_text
        assert "58 57  DATA: 16h3C2A" in updated_text
        assert "55 54  DATA: 16h3C2A" in updated_text

        # 验证 CFG22 的 16h0010 置位第 13 位变成了 16h2010 (0x0010 | 0x2000 = 0x2010)
        assert "CFG22  VAL: 16h2010" in updated_text

        # 验证无关寄存器保持不变
        assert "OTHER_REG    31 30  DATA: 16h0001" in updated_text

    def test_calculate_calibration_registers_exact_spec(self):
        """修复问题15(第3/7项): 验证 10-bit [-480,+480] -> 16-bit [0,65535](0对应32767) 映射、扣除零位漂移、3D=F1及全大写输出"""
        processor = CalibrationProcessor(scale_factor=1.5, span_min=100.0, span_max=3600.0)

        # 场景 1: 对应设计工程师示例 (0.6 LSB/g, ±160g = ±96 LSB -> ±240g = ±144 LSB)
        # 144 / 961 * 65536 = 9820.17 -> min_foc = round(32767 - 9820.17) = 22947 = 0x59A3
        # max_foc = round(32767 + 9820.17) = 42587 = 0xA65B, span_foc = 19640
        # ratio = round(961 * 2^20 / (19640 + 1)) = 51305 = 0x0000C869
        info = processor.calculate_calibration_registers(96.0, -96.0)
        assert info["span"] == 288.0
        assert info["min_foc_16bit"] == 22947
        assert info["max_foc_16bit"] == 42587
        assert info["adj_min_hex"] == "59A3"
        assert info["adj_32_hex"] == "0000C869"
        assert info["adj_maxh_hex"] == "0000"
        assert info["adj_max_hex"] == "C869"
        assert info["register_bytes"] == {
            "5b": "59",
            "5a": "A3",
            "58": "C8",
            "57": "69",
            "55": "00",
            "54": "00",
            "3d": "F1",
            "3a": "24",
            "39": "0E",
            "37": "00",
            "36": "00",
        }

        txt = processor.format_register_config_text(info["register_bytes"])
        assert txt == "5B 59\n5A A3\n58 C8\n57 69\n55 00\n54 00\n3D F1\n3A 24\n39 0E\n37 00\n36 00\n"
        assert processor.parse_register_config_text(txt) == info["register_bytes"]
        # 验证 1 位十六进制输入 (如 39 e) 自动补零并大写为 0E
        assert processor.parse_register_config_text("3d f1\n3a 24\n39 e\n37 00\n36 00\n") == {
            "3d": "F1", "3a": "24", "39": "0E", "37": "00", "36": "00"
        }

        # 场景 2 (修复问题15-第3项): 零位漂移误差扣除
        # +160g 原始=98.0 (0g零位=-1.5) -> 净值=+99.5; -160g 原始=-100.0 (0g零位=-1.5) -> 净值=-98.5
        info_z = processor.calculate_calibration_registers(98.0, -100.0, pos_zero_mean=-1.5, neg_zero_mean=-1.5)
        assert abs(info_z["net_pos_160g"] - 99.5) < 1e-6
        assert abs(info_z["net_neg_160g"] - (-98.5)) < 1e-6
        # 与不扣零偏相比，扣零偏后 min_foc 反映的是真实的 -98.5*1.5 而不是 -100*1.5
        info_no_z = processor.calculate_calibration_registers(98.0, -100.0)
        assert info_z["min_foc_16bit"] != info_no_z["min_foc_16bit"]

    def test_surgical_register_txt_patch_no_extra_changes(self):
        """验证附件 1.txt 格式精准修改: 仅修改目标寄存器(如 5b 01 -> 5b 02, 3d 00 -> 3d F1)，写入值全部保持大写，绝不改动其他行"""
        original = "5b 01\r\n5a 02\r\n5c 03\r\n58 00\r\n57 00\r\n55 3c\r\n54 10\r\n3d 00\r\n01 ff  # keep comment\r\n"
        updated, cnt, changes = CalibrationProcessor.patch_register_txt_content(original, {"5b": "0a", "3d": "f1"})
        assert cnt == 2
        assert changes == ["5b 01 -> 5b 0A", "3d 00 -> 3d F1"]
        expected = "5b 0A\r\n5a 02\r\n5c 03\r\n58 00\r\n57 00\r\n55 3c\r\n54 10\r\n3d F1\r\n01 ff  # keep comment\r\n"
        assert updated == expected

    def test_batch_patch_register_files_both_modes(self, tmp_path):
        """验证文件夹/批量选择 TXT 精准修改：支持统一规则修改与按芯片配置目录+附加寄存器(3D F1等)合并修改，全部大写"""
        src_dir = tmp_path / "src_txts"
        src_dir.mkdir()
        f1 = src_dir / "000300020001.txt"
        f2 = src_dir / "000300020002.txt"
        base_content = "00 aa\n5b 00\n5a 00\n5c 03\n58 00\n57 00\n55 3c\n54 10\n3d 00\nff 99\n"
        f1.write_text(base_content, encoding="utf-8")
        f2.write_text(base_content, encoding="utf-8")

        # 1. 统一规则模式: 改 3d 00 -> 3d F1 (保持大写)
        out1 = tmp_path / "out_global"
        res_g = CalibrationProcessor.batch_patch_register_files(
            target_txt_files=[str(f1), str(f2)],
            global_updates={"3d": "f1"},
            output_dir=str(out1),
            in_place=False,
        )
        assert res_g["modified_files"] == 2
        assert res_g["total_replacements"] == 2
        assert (out1 / "000300020001-after-calibration.txt").read_text(encoding="utf-8") == base_content.replace("3d 00", "3d F1")
        assert f1.read_text(encoding="utf-8") == base_content

        # 2. 按芯片标定配置目录自动匹配 + 附加统一寄存器 (不止 6 处: 6 处标度因数 + 3D F1 + 5C 09)
        cfg_dir = tmp_path / "Calibration_Registers"
        cfg_dir.mkdir()
        (cfg_dir / "000300020001-calibration-data.txt").write_text(
            "5B 59\n5A A3\n58 C8\n57 69\n55 00\n54 00\n", encoding="utf-8"
        )
        out2 = tmp_path / "out_per_chip"
        res_c = CalibrationProcessor.batch_patch_register_files(
            target_txt_files=[str(f1), str(f2)],
            global_updates={"3d": "F1", "5c": "09"},
            per_chip_config_dir=str(cfg_dir),
            output_dir=str(out2),
            in_place=False,
        )
        assert res_c["modified_files"] == 1
        assert res_c["skipped_files"] == 1
        assert res_c["total_replacements"] == 8
        patched_1 = (out2 / "000300020001-after-calibration.txt").read_text(encoding="utf-8")
        assert patched_1 == "00 aa\n5b 59\n5a A3\n5c 09\n58 C8\n57 69\n55 00\n54 00\n3d F1\nff 99\n"

        # 3. 标定配置目录为空目录 (无任何已有标定配置文件) -> 回退仅按配置框内的 global_updates 修改全部器件
        empty_cfg_dir = tmp_path / "Empty_Cal_Dir"
        empty_cfg_dir.mkdir()
        out3 = tmp_path / "out_empty_dir_fallback"
        res_empty = CalibrationProcessor.batch_patch_register_files(
            target_txt_files=[str(f1), str(f2)],
            global_updates={"3d": "F1", "3a": "24"},
            per_chip_config_dir=str(empty_cfg_dir),
            output_dir=str(out3),
            in_place=False,
        )
        assert res_empty["modified_files"] == 2
        assert res_empty["skipped_files"] == 0
        assert res_empty["total_replacements"] == 2

        # 4. 修改16-第9项: 兼容上层多 LOT 目录 (如 Normal_Lot/LOT1/Calibration_Registers + LOT2/Calibration_Registers) 自动递归检测
        multi_lot_root = tmp_path / "Normal_Lot"
        lot1_cal = multi_lot_root / "LOT1" / "Calibration_Registers"
        lot2_cal = multi_lot_root / "LOT2" / "Calibration_Registers"
        lot1_cal.mkdir(parents=True)
        lot2_cal.mkdir(parents=True)
        (lot1_cal / "000300020001-calibration-data.txt").write_text(
            "5B 11\n5A 22\n58 33\n57 44\n55 00\n54 00\n", encoding="utf-8"
        )
        (lot2_cal / "000300020002-calibration-data.txt").write_text(
            "5B AA\n5A BB\n58 CC\n57 DD\n55 00\n54 00\n", encoding="utf-8"
        )
        out4 = tmp_path / "out_multi_lot"
        res_multi = CalibrationProcessor.batch_patch_register_files(
            target_txt_files=[str(f1), str(f2)],
            global_updates={"3d": "F1"},
            per_chip_config_dir=str(multi_lot_root),
            output_dir=str(out4),
            in_place=False,
        )
        assert res_multi["modified_files"] == 2
        assert res_multi["skipped_files"] == 0
        assert "5b 11" in (out4 / "000300020001-after-calibration.txt").read_text(encoding="utf-8")
        assert "5b AA" in (out4 / "000300020002-after-calibration.txt").read_text(encoding="utf-8")

