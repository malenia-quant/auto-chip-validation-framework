"""
CentrifugeProcessor 单元测试用例集
对应 TC-CENT-001, TC-REUSE-002
"""

import os
import sys
import numpy as np
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data_processor")))

from processor.centrifuge_processor import CentrifugeProcessor


class TestCentrifugeProcessor:
    """测试离心机加减速动态过滤、稳态提取与均值计算"""

    def test_steady_state_cropping(self):
        """TC-CENT-001: 校验前 30 帧过渡态过滤与不超过 50 点稳态截取"""
        processor = CentrifugeProcessor(discard_frames=30, steady_points_max=50, min_length=10)

        # 构造长度为 120 的仿真台阶段
        raw_segment = np.ones(120) * 850.0

        cropped = processor.crop_steady_state(raw_segment)
        assert cropped is not None
        # 截取长度应严格等于 steady_points_max (50 点)
        assert len(cropped) == 50
        assert np.all(cropped == 850.0)

        # 构造过短的数据段 (小于 30 帧) -> 应被判定为无效并返回 None
        short_segment = np.ones(25) * 850.0
        assert processor.crop_steady_state(short_segment) is None

        # 构造仅略大于 30 帧但不足 min_length 的数据段 -> 返回 None
        barely_segment = np.ones(35) * 850.0  # 裁剪后仅剩 5 点 < 10 点
        assert processor.crop_steady_state(barely_segment) is None

    def test_edge_detection_and_mean_calculation(self):
        """TC-REUSE-002: 仿真完整离心机阶梯信号并提取稳态均值"""
        processor = CentrifugeProcessor(
            discard_frames=30,
            steady_points_max=50,
            min_length=10,
            zero_division_p=30.0,
            zero_division_n=-30.0,
            valid_code_limit=0.0,  # 传统合成 ±850 测试波形关闭 480 限制
        )

        # 构造带前置零位、正向台阶、中间零位、负向台阶的完整信号 (长度 600)
        signal = np.zeros(600)
        # 正向台阶: index 50 ~ 250，设定前 30 帧为上升过渡 (0 -> 850)，其后稳定在 850
        signal[50:80] = np.linspace(0, 850, 30)
        signal[80:250] = 850.0

        # 负向台阶: index 350 ~ 550，设定前 30 帧为下降过渡 (0 -> -850)，其后稳定在 -850
        signal[350:380] = np.linspace(0, -850, 30)
        signal[380:550] = -850.0

        pos_mean, neg_mean = processor.process_series_mean(signal)

        assert pos_mean is not None
        assert neg_mean is not None
        # 校验提取出的稳态均值
        assert abs(pos_mean - 850.0) < 5.0
        assert abs(neg_mean - (-850.0)) < 5.0

    def test_staircase_plot_creation(self, tmp_path):
        """测试阶梯图 PNG 生成"""
        processor = CentrifugeProcessor()
        signal = np.zeros(100)
        signal[20:80] = 500.0

        plot_path = tmp_path / "test_staircase.png"
        processor.create_staircase_plot(signal, "Test Plot", str(plot_path))

        assert plot_path.exists()
        assert plot_path.stat().st_size > 1000

    def test_adaptive_multi_stage_plateau_0_80_160_0(self):
        """TC-NEW-008: 校验新测试工况 0g -> 80g -> 160g -> 0g 多段连续突变检测与自适应无固定点数均值提取"""
        processor = CentrifugeProcessor(steady_points_max=0)

        # 构造 0g -> 80g -> 160g -> 0g 连续阶跃时序 (总长 200 帧)
        signal = np.zeros(200)
        # 0 ~ 20: 0g (基线 0 LSB)
        # 20 ~ 30: 突变加载 1 (0 -> 160 LSB, 80g)
        signal[20:30] = np.linspace(0, 160, 10)
        # 30 ~ 70: 80g 稳态平台 (40 帧，均值 160 LSB)
        signal[30:70] = 160.0 + np.random.normal(0, 0.5, 40)
        # 70 ~ 80: 突变加载 2 (160 -> 320 LSB, 160g)
        signal[70:80] = np.linspace(160, 320, 10)
        # 80 ~ 160: 160g 稳态平台 (80 帧，均值 320 LSB)
        signal[80:160] = 320.0 + np.random.normal(0, 0.5, 80)
        # 160 ~ 175: 降速停止 (320 -> 0 LSB)
        signal[160:175] = np.linspace(320, 0, 15)
        # 175 ~ 200: 0g 停止

        plateaus = processor.detect_adaptive_plateaus(signal)
        # 校验分级与均值提取
        assert plateaus["mean_0"] is not None
        assert abs(plateaus["mean_0"]) < 5.0

        assert plateaus["mean_80_pos"] is not None
        assert abs(plateaus["mean_80_pos"] - 160.0) < 5.0

        assert plateaus["mean_160_pos"] is not None
        assert abs(plateaus["mean_160_pos"] - 320.0) < 5.0

        # 160g 平台由于有 80 帧，自适应提取应远超过旧版 50 点限制
        p160_list = [p for p in plateaus["plateaus"] if p["stage"] == "160g"]
        assert len(p160_list) > 0
        assert p160_list[0]["count"] > 50  # 证明彻底解除了 50 点死板限制

        pos_m, neg_m = processor.process_series_mean(signal)
        assert pos_m is not None
        assert abs(pos_m - 320.0) < 5.0

    def test_real_110k_four_step_waveform_and_dual_axis_merge(self, tmp_path):
        """复现现场实测 11 万点 4 台阶波形 (0 -> -25 -> -50 -> -75 -> -100 -> 缓坡降速 -> 0) 与双轴合流解析"""
        import time
        rng = np.random.default_rng(42)

        def build_4step_waveform(sign: float) -> np.ndarray:
            n = 110000
            sig = np.zeros(n, dtype=float)
            # 0..6000: 0g 基线
            sig[0:6000] = rng.normal(0.0, 0.4, 6000)
            # 4 个台阶: 25, 50, 75, 100 LSB (每台阶约 12000 点，爬坡 2000 点)
            steps = [25.0, 50.0, 75.0, 100.0]
            cur = 6000
            prev_v = 0.0
            for val in steps:
                target = sign * val
                sig[cur : cur + 2000] = np.linspace(prev_v, target, 2000) + rng.normal(0.0, 0.4, 2000)
                cur += 2000
                sig[cur : cur + 12000] = target + rng.normal(0.0, 0.4, 12000)
                cur += 12000
                prev_v = target
            # 62000..105000: 43000 点缓慢弯曲降速回到 0g
            t = np.linspace(0.0, 1.0, 43000)
            sig[62000:105000] = prev_v * ((1.0 - t) ** 1.4) + rng.normal(0.0, 0.4, 43000)
            # 105000..110000: 0g 停止
            sig[105000:110000] = rng.normal(0.0, 0.4, 5000)
            return np.round(sig)  # 模拟真实 10-bit 整型量化码值

        sig_ax1 = build_4step_waveform(-1.0)
        sig_ax2 = build_4step_waveform(+1.0)

        processor = CentrifugeProcessor(steady_points_max=0)
        t0 = time.perf_counter()
        res1 = processor.detect_adaptive_plateaus(sig_ax1)
        res2 = processor.detect_adaptive_plateaus(sig_ax2)
        elapsed = time.perf_counter() - t0

        # 必须毫秒级完成，严禁卡死
        assert elapsed < 2.0, f"11万点双轴解析耗时过长: {elapsed:.2f}s"

        # 精确识别 4 个负向台阶与 4 个正向台阶，且完全剔除 43000 点缓慢降速斜坡
        assert res1["num_steps"] == 4, f"Axis1 预期 4 台阶，实际 {res1['num_steps']}: {res1['step_means_neg']}"
        assert res2["num_steps"] == 4, f"Axis2 预期 4 台阶，实际 {res2['num_steps']}: {res2['step_means_pos']}"

        for expected, actual in zip([-25.0, -50.0, -75.0, -100.0], res1["step_means_neg"]):
            assert abs(actual - expected) < 1.5
        for expected, actual in zip([25.0, 50.0, 75.0, 100.0], res2["step_means_pos"]):
            assert abs(actual - expected) < 1.5

        assert abs(res1["mean_160_neg"] - (-100.0)) < 1.5
        assert abs(res2["mean_160_pos"] - 100.0) < 1.5
        assert abs(res1["mean_0"]) < 2.0

        # 双轴合流解析与过程图输出 (8 个有序台阶: -100,-75,-50,-25,+25,+50,+75,+100)
        merged = processor.merge_dual_axis_channel(
            sig_ax1, sig_ax2, p1_res=res1, p2_res=res2, fixed_step_g=40.0
        )
        assert len(merged["merged_step_means"]) == 8
        assert merged["merged_raw"].shape[0] == 220000
        assert merged["fit_result"] is not None
        assert abs(merged["fit_result"]["slope_lsb_per_g"] - 0.625) < 0.05
        assert merged["fit_result"]["max_nonlinearity_pct"] < 2.0

        wf_png = tmp_path / "merged_wf.png"
        st_png = tmp_path / "merged_staircase.png"
        processor.create_dual_axis_merged_waveform_plot(sig_ax1, sig_ax2, res1, res2, "Test DualAxis", str(wf_png))
        processor.create_dual_axis_staircase_plot(merged["combined_segments"], "Test Staircase", str(st_png))
        assert wf_png.exists() and wf_png.stat().st_size > 2000
        assert st_png.exists() and st_png.stat().st_size > 2000

    def test_real_lab_error_codes_resonance_reset_and_span_gate(self):
        """复现现场 11 张实测图全部故障与鲁棒识别场景: >480/<-480错误码忽略、120g共振重启/死机Fail、Span>100跳变Fail、同级防重复切分、边界无崩溃"""
        rng = np.random.default_rng(100)
        processor = CentrifugeProcessor(steady_points_max=0, valid_code_limit=480.0, max_jump_span=100.0)

        def base_4step(steps=(23.0, 47.0, 72.0, 96.0), sign=1.0):
            sig = np.zeros(115000, dtype=float)
            sig[0:8000] = rng.normal(0.0, 0.3, 8000)
            cur, prev = 8000, 0.0
            for v in steps:
                tgt = sign * v
                sig[cur : cur + 2000] = np.linspace(prev, tgt, 2000) + rng.normal(0.0, 0.3, 2000)
                cur += 2000
                sig[cur : cur + 12000] = tgt + rng.normal(0.0, 0.3, 12000)
                cur += 12000
                prev = tgt
            t = np.linspace(0.0, 1.0, 40000)
            sig[64000:104000] = prev * ((1.0 - t) ** 1.3) + rng.normal(0.0, 0.3, 40000)
            sig[104000:] = rng.normal(0.0, 0.3, 11000)
            return np.round(sig)

        # 场景 1 (实测图 1/3/9: 000035810005): 开头有 -500/487 错误码，第4台阶 50000~58000 夹杂 508 错误码脉冲，底层台阶正常
        s_case1 = base_4step((23.0, 47.0, 72.0, 96.0), sign=1.0)
        s_case1[0:5] = [-500, -499, -496, 487, 487]
        # 50000..58000 交替出现 508 错误码
        s_case1[50000:58000:2] = 508.0
        r1 = processor.detect_adaptive_plateaus(s_case1)
        assert r1["error_code_count"] >= 4005
        assert r1["is_fault"] is False
        assert r1["num_steps"] == 4, f"场景1应完整识别4台阶，实际 {r1['num_steps']}: {r1['step_means_pos']}"
        for exp, act in zip([23.0, 47.0, 72.0, 96.0], r1["step_means_pos"]):
            assert abs(act - exp) < 2.0

        # 场景 2 (实测图 2: 000035810018): 120g 处共振爆发后一直锁死输出 500 (>480) 死机 -> 必须判 Fail
        s_case2 = base_4step((25.0, 50.0, 75.0, 100.0), sign=1.0)
        s_case2[38000:48000:2] = 508.0
        s_case2[48000:] = 500.0
        r2 = processor.detect_adaptive_plateaus(s_case2)
        assert r2["is_fault"] is True

        # 场景 3 (实测图 4: 00003581000B): 120g(+75) 处出现 508 尖峰后骤降归零 (器件重启停止工作) -> 必须判 Fail
        s_case3 = base_4step((25.0, 50.0, 75.0, 100.0), sign=1.0)[:46000]
        s_case3[39000:39020] = 508.0
        s_case3[39020:] = 0.0
        r3 = processor.detect_adaptive_plateaus(s_case3)
        assert r3["is_fault"] is True

        # 场景 4 (实测图 5: 000035810007): 120g 共振重启后码值掉到 +25 并反向漂移到 -60 -> 必须判 Fail
        s_case4 = base_4step((25.0, 50.0, 75.0, 100.0), sign=1.0)
        s_case4[38000:48000:2] = 508.0
        s_case4[48000:62000] = 25.0
        s_case4[62000:88000] = np.linspace(25.0, -60.0, 26000)
        s_case4[88000:100000:2] = 508.0
        r4 = processor.detect_adaptive_plateaus(s_case4)
        assert r4["is_fault"] is True

        # 场景 5 (实测图 10: B2-S1 00003581019): 首尾 -500 尖峰 + 第1台阶中段轻微扰动，严禁拆成 2 个重复台阶
        s_case5 = base_4step((24.5, 48.0, 74.0, 99.0), sign=-1.0)
        s_case5[0:10] = -500.0
        s_case5[-10:] = -500.0
        # 第 1 台阶中段人为制造 1500 点轻微抖动，测试缝合逻辑
        s_case5[15000:16500] = -24.5 + np.sin(np.linspace(0, 12 * np.pi, 1500)) * 4.0
        r5 = processor.detect_adaptive_plateaus(s_case5)
        assert r5["is_fault"] is False
        assert r5["num_steps"] == 4, f"场景5第1台阶被错误拆分: {r5['step_means_neg']}"

        # 场景 6 (实测图 8 报错): 零偏 +5 与台阶 50.0 位于边界时严禁抛出 `is not in list`
        s_case6 = base_4step((25.0, 50.0, 75.0, 100.0), sign=1.0) + 5.0
        r6 = processor.detect_adaptive_plateaus(s_case6)
        assert r6["num_steps"] == 4

        # 场景 7: 有效码值内发生 Span > 100 的错误跳变 -> 必须判 Fail 且不视为正确台阶
        s_case7 = base_4step((25.0, 50.0, 75.0, 100.0), sign=1.0)
        s_case7[28000:28050] = 210.0  # 相对 50 跳变 160 > 100
        r7 = processor.detect_adaptive_plateaus(s_case7)
        assert r7["is_fault"] is True
        assert r7["max_valid_jump"] > 100.0

    def test_expected_step_count_strict_4_and_2_gate(self):
        """修复问题13 & 14: 合理台阶门禁取消兼容，严格 4 台阶(40/80/120/160g)不兼容 2 台阶，严格 2 台阶(80/160g)不兼容 4 台阶"""
        rng = np.random.default_rng(2026)

        def build_steps(step_vals, sign=1.0):
            pts = [rng.normal(0.0, 0.25, 3000)]
            prev = 0.0
            for v in step_vals:
                tgt = sign * v
                pts.append(np.linspace(prev, tgt, 800) + rng.normal(0.0, 0.25, 800))
                pts.append(tgt + rng.normal(0.0, 0.25, 6000))
                prev = tgt
            pts.append(np.linspace(prev, 0.0, 8000) + rng.normal(0.0, 0.25, 8000))
            pts.append(rng.normal(0.0, 0.25, 3000))
            return np.round(np.concatenate(pts))

        sig_4 = build_steps([25.0, 50.0, 75.0, 100.0], sign=1.0)     # 40/80/120/160g
        sig_2 = build_steps([50.0, 100.0], sign=-1.0)                # 80/160g
        sig_3 = build_steps([25.0, 50.0, 75.0], sign=1.0)            # 缺160g，无异常跳变
        sig_1 = build_steps([25.0], sign=1.0)                        # 仅1个台阶，无异常跳变
        sig_0 = np.round(rng.normal(0.0, 0.25, 20000))               # 纯0g无台阶
        sig_bad_ratio = build_steps([20.0, 35.0, 48.0, 100.0], sign=1.0)  # 4台阶但比例畸变

        # 1. 修改16 261127-第3项: settings.ini 默认固定为 2 台阶模式 (80/160g)，120g 共振取消四台阶
        config_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "data_processor", "config", "settings.ini")
        )
        proc_default_2 = CentrifugeProcessor(config_path=config_path)
        assert proc_default_2.expected_step_counts == (2,)

        # 默认 2 台阶模式: 2台阶(80/160g)通过；4台阶、3台阶、1台阶、0台阶全部判 Fail
        assert proc_default_2.detect_adaptive_plateaus(sig_2)["is_fault"] is False
        assert proc_default_2.detect_adaptive_plateaus(sig_4)["is_fault"] is True
        assert proc_default_2.detect_adaptive_plateaus(sig_3)["is_fault"] is True
        assert proc_default_2.detect_adaptive_plateaus(sig_1)["is_fault"] is True
        assert proc_default_2.detect_adaptive_plateaus(sig_0)["is_fault"] is True

        # 显式 4 台阶测试保留门禁比例与阶数校验覆盖
        proc_strict_4 = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(4,))
        r4 = proc_strict_4.detect_adaptive_plateaus(sig_4)
        assert r4["is_fault"] is False and r4["num_steps"] == 4
        r2_in_4 = proc_strict_4.detect_adaptive_plateaus(sig_2)
        assert r2_in_4["is_fault"] is True
        assert any("合理台阶数不符" in msg for msg in r2_in_4["fault_reasons"])
        r_bad = proc_strict_4.detect_adaptive_plateaus(sig_bad_ratio)
        assert r_bad["is_fault"] is True
        assert any("台阶幅值比例异常" in msg for msg in r_bad["fault_reasons"])

        # 2. 即使误传 "2,4"，parse_expected_step_counts 也不兼容
        assert CentrifugeProcessor.parse_expected_step_counts("2,4") == (4,)

        # 3. 严格 2 台阶模式 (80g/160g): 2 台阶 Pass，4 台阶和 3 台阶均判 Fail
        proc_strict_2 = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))
        assert proc_strict_2.detect_adaptive_plateaus(sig_2)["is_fault"] is False
        assert proc_strict_2.detect_adaptive_plateaus(sig_4)["is_fault"] is True
        assert proc_strict_2.detect_adaptive_plateaus(sig_3)["is_fault"] is True

        # 4. 修改16: 二次烧录开启 SOC 仅测 160g 单台阶模式 (1,) — 支持轻微 SOC 缓漂并严格要求 1 台阶
        sig_160_soc = np.round(np.concatenate([
            rng.normal(0.0, 0.3, 3000),
            np.linspace(0.0, 310.0, 1200) + rng.normal(0.0, 0.3, 1200),
            # 模拟 SOC 轻微向下缓漂 12 LSB (310 -> 298)
            np.linspace(310.0, 298.0, 8000) + rng.normal(0.0, 0.4, 8000),
            np.linspace(298.0, 0.0, 6000) + rng.normal(0.0, 0.3, 6000),
            rng.normal(0.0, 0.3, 3000),
        ]))
        proc_c2_160g = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(1,))
        r_soc = proc_c2_160g.detect_adaptive_plateaus(sig_160_soc)
        assert r_soc["is_fault"] is False, f"160g SOC 单台阶应 Pass，实际异常: {r_soc['fault_reasons']}"
        assert r_soc["num_steps"] == 1
        assert r_soc["mean_160_pos"] is not None and abs(r_soc["mean_160_pos"] - 304.0) < 8.0
        # 160g 单台阶模式下，多台阶波形 (4 台阶) 应报不符
        assert proc_c2_160g.detect_adaptive_plateaus(sig_4)["is_fault"] is True

    def test_short_dwell_80g_160g_with_long_curved_decel(self):
        """修改16-第6项: 复现现场 00013583000D_B4S6_Axis2_Waveform.png 短保压双台阶 + 3.5万点长缓坡减速波形"""
        rng = np.random.default_rng(20261201)
        proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        def build_short_dwell_waveform(dwell_80: int, dwell_160: int, sign: float = 1.0) -> np.ndarray:
            parts = [
                # 0..4000: 上电瞬态 + 0g 基线
                np.concatenate([np.linspace(sign * 7.0, 0.0, 600), rng.normal(0.0, 0.2, 3400)]),
                # 4000..8000: 0 -> 80g 爬坡 (~49.5 LSB)
                np.linspace(0.0, sign * 49.5, 4000) + rng.normal(0.0, 0.25, 4000),
                # 80g 短保压台阶 (含轻微 0.5 LSB 漂移，验证不被中间单调斜坡过滤器误删)
                np.linspace(sign * 49.2, sign * 49.8, dwell_80) + rng.normal(0.0, 0.25, dwell_80),
                # 80g -> 160g 爬坡 (~99.0 LSB)
                np.linspace(sign * 49.8, sign * 99.0, 4000) + rng.normal(0.0, 0.25, 4000),
                # 160g 短保压台阶
                sign * 99.0 + rng.normal(0.0, 0.25, dwell_160),
            ]
            # 35,000 点缓慢弯曲降速到 ~7 LSB (模拟惯性滑行未完全回零)
            t = np.linspace(0.0, 1.0, 35000)
            decel = sign * (7.0 + (99.0 - 7.0) * ((1.0 - t) ** 1.45)) + rng.normal(0.0, 0.25, 35000)
            parts.append(decel)
            return np.round(np.concatenate(parts))

        # 场景 A: 复现截图 (~51,000 点，80g 与 160g 保压各 2000 点)
        sig_2000 = build_short_dwell_waveform(dwell_80=2000, dwell_160=2000, sign=1.0)
        res_2000 = proc.detect_adaptive_plateaus(sig_2000)
        assert res_2000["is_fault"] is False, f"短保压2000点双台阶应Pass，实际异常: {res_2000['fault_reasons']}"
        assert res_2000["num_steps"] == 2, f"预期2台阶(80/160g)，实际 {res_2000['num_steps']}: {res_2000['step_means_pos']}"
        assert abs(res_2000["mean_80_pos"] - 49.5) < 1.5
        assert abs(res_2000["mean_160_pos"] - 99.0) < 1.5

        # 场景 B: 更极端的短旋转时间 (80g 与 160g 保压仅 800 点，负向轴)
        sig_800 = build_short_dwell_waveform(dwell_80=800, dwell_160=800, sign=-1.0)
        res_800 = proc.detect_adaptive_plateaus(sig_800)
        assert res_800["is_fault"] is False, f"极短保压800点双台阶应Pass，实际异常: {res_800['fault_reasons']}"
        assert res_800["num_steps"] == 2, f"预期2台阶(80/160g)，实际 {res_800['num_steps']}: {res_800['step_means_neg']}"
        assert abs(res_800["mean_80_neg"] - (-49.5)) < 1.5
        assert abs(res_800["mean_160_neg"] - (-99.0)) < 1.5

    def test_no_false_plateaus_on_long_quantized_deceleration_tail(self):
        """复现现场 B3-S2 (000035830007) 9.9 万点长缓坡减速波形：严禁在 7~8 万点减速尾部多检出假台阶 (如 S1: 17.4)"""
        rng = np.random.default_rng(20261202)
        proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        for exp, tail_len in ((2.2, 50500), (1.4, 75000), (3.0, 50500)):
            parts = [
                np.concatenate([np.linspace(7.0, 0.0, 500), rng.normal(0.0, 0.15, 12500)]),
                np.linspace(0.0, 52.3, 5500) + rng.normal(0.0, 0.15, 5500),
                52.3 + rng.normal(0.0, 0.15, 12000),
                np.linspace(52.3, 107.0, 6000) + rng.normal(0.0, 0.15, 6000),
                107.0 + rng.normal(0.0, 0.15, 12000),
                2.5 + (107.0 - 2.5) * ((1.0 - np.linspace(0.0, 1.0, tail_len)) ** exp) + rng.normal(0.0, 0.15, tail_len),
            ]
            sig = np.round(np.concatenate(parts))
            res = proc.detect_adaptive_plateaus(sig)
            assert res["is_fault"] is False, f"exp={exp}, tail={tail_len} 应严格 Pass，实际异常: {res['fault_reasons']}"
            assert res["num_steps"] == 2, (
                f"exp={exp}, tail={tail_len} 严禁在减速尾部多检出假台阶，预期2个，实际{res['num_steps']}: {res['step_means_pos']}"
            )
            assert abs(res["mean_80_pos"] - 52.3) < 1.5
            assert abs(res["mean_160_pos"] - 107.0) < 1.5

    def test_no_false_boundary_stub_when_stopped_mid_deceleration(self):
        """复现现场 B2-S5 (000035840065) 2.96 万点波形：减速至 -44 LSB 时提前停止采集，严禁在末尾 29300~29600 多检出假台阶 S1:-44.0"""
        rng = np.random.default_rng(20261203)
        proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        parts = [
            np.concatenate([np.linspace(7.0, 0.0, 200), rng.normal(0.0, 0.15, 1100)]),
            np.linspace(0.0, -50.0, 4000) + rng.normal(0.0, 0.15, 4000),
            -50.0 + rng.normal(0.0, 0.15, 1700),
            np.linspace(-50.0, -101.0, 4300) + rng.normal(0.0, 0.15, 4300),
            -101.0 + rng.normal(0.0, 0.15, 1700),
            # 减速斜坡到 -44 LSB 后人工点击停止采集，末尾 300 点停留在同一量化整数 -44
            np.linspace(-101.0, -44.0, 16300) + rng.normal(0.0, 0.15, 16300),
            np.full(300, -44.0),
        ]
        sig = np.round(np.concatenate(parts))
        res = proc.detect_adaptive_plateaus(sig)
        assert res["is_fault"] is False, f"提前停止采集的正常双台阶波形应 Pass，实际异常: {res['fault_reasons']}"
        assert res["num_steps"] == 2, f"严禁在末尾多检出 -44 假台阶，预期2个，实际{res['num_steps']}: {res['step_means_neg']}"
        assert abs(res["mean_80_neg"] - (-50.0)) < 1.5
        assert abs(res["mean_160_neg"] - (-101.0)) < 1.5

        # 复现现场 B4-S5 (0000358500A8) 3.71 万点波形: 减速至 36.9 后又继续下降约 100 点才停止 (非紧贴末尾点)
        parts_b4s5 = [
            np.concatenate([np.linspace(8.0, 0.0, 400), rng.normal(0.0, 0.15, 5300)]),
            np.linspace(0.0, 49.7, 3900) + rng.normal(0.0, 0.15, 3900),
            49.7 + rng.normal(0.0, 0.15, 1900),
            np.linspace(49.7, 100.9, 4100) + rng.normal(0.0, 0.15, 4100),
            100.9 + rng.normal(0.0, 0.15, 1900),
            np.linspace(100.9, 37.0, 19000) + rng.normal(0.0, 0.15, 19000),
            np.full(450, 36.9),
            np.linspace(36.9, 35.5, 120),
        ]
        sig_b4s5 = np.round(np.concatenate(parts_b4s5))
        res_b4s5 = proc.detect_adaptive_plateaus(sig_b4s5)
        assert res_b4s5["is_fault"] is False, f"B4-S5 波形应严格 Pass，实际异常: {res_b4s5['fault_reasons']}"
        assert res_b4s5["num_steps"] == 2, f"严禁在滑行减速段 36.9 处多检出假台阶，实际{res_b4s5['num_steps']}: {res_b4s5['step_means_pos']}"
        assert abs(res_b4s5["mean_80_pos"] - 49.7) < 1.5
        assert abs(res_b4s5["mean_160_pos"] - 100.9) < 1.5

    def test_poweron_startup_jump_filtered_for_accurate_zero_baseline(self):
        """修改19-第3项: 过滤最开始上电不稳定期的大幅跳变，并按众数计算 0g 零位 (绝大多数为 -1 时严格返回 -1.0)"""
        rng = np.random.default_rng(20261216)
        proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        # 构造上电前 90 点存在巨大不稳定跳变 (+340 -> -210 -> +120 -> 衰减)，随后静止 0g 绝大部分为 -1 (混有少量 -2 / 0 抖动)
        poweron_glitch = np.concatenate([
            np.array([340.0, 290.0, -210.0, -180.0, 140.0, 95.0, -60.0, 45.0] * 6),  # 48 点剧烈上电跳变
            np.linspace(35.0, -1.0, 42),  # 42 点上电衰减收敛
        ])
        settled_zero = np.full(3500, -1.0)
        settled_zero[:200] = -2.0  # 即使混有少量 -2 漂移点，众数仍严格为 -1.0
        ramp_80 = np.linspace(-1.0, 49.0, 2500) + rng.normal(0.0, 0.15, 2500)
        plat_80 = 49.0 + rng.normal(0.0, 0.15, 3000)
        ramp_160 = np.linspace(49.0, 99.0, 2500) + rng.normal(0.0, 0.15, 2500)
        plat_160 = 99.0 + rng.normal(0.0, 0.15, 3000)
        decel = np.linspace(99.0, -1.0, 5000) + rng.normal(0.0, 0.15, 5000)
        sig = np.round(np.concatenate([poweron_glitch, settled_zero, ramp_80, plat_80, ramp_160, plat_160, decel]))

        res = proc.detect_adaptive_plateaus(sig)
        assert res["poweron_trimmed_points"] >= 80, f"应滤除上电不稳定跳变段，实际裁切 {res['poweron_trimmed_points']}"
        assert res["is_fault"] is False, f"上电初始跳变过滤后应正常 Pass，实际异常: {res['fault_reasons']}"
        assert res["num_steps"] == 2
        assert res["mean_0"] == -1.0, f"0g 零位应按众数精确等于 -1.0 LSB，实际 {res['mean_0']}"
        assert abs(res["mean_80_pos"] - 49.0) < 1.5
        assert abs(res["mean_160_pos"] - 99.0) < 1.5

    def test_zero_baseline_excludes_post_peak_coastdown_tail(self):
        """根因回归测试: 峰值后降速末端停留在 +7 LSB / -6 LSB (< zero_thresh) 时，严禁混入 0g 基线且按众数精确输出 -1.0"""
        rng = np.random.default_rng(20261217)
        proc = CentrifugeProcessor(steady_points_max=0, expected_step_counts=(2,))

        # 正向测试: 起转前静止 0g 绝大部分为 -1 LSB，80g=+49，160g=+98，降速后未完全停转在 +7.0 LSB 持续 4000 点
        pos_sig = np.round(np.concatenate([
            np.full(3500, -1.0),
            np.linspace(-1.0, 49.0, 2000) + rng.normal(0.0, 0.15, 2000),
            49.0 + rng.normal(0.0, 0.15, 2000),
            np.linspace(49.0, 98.0, 2000) + rng.normal(0.0, 0.15, 2000),
            98.0 + rng.normal(0.0, 0.15, 2000),
            np.linspace(98.0, 7.0, 6000) + rng.normal(0.0, 0.15, 6000),
            7.0 + rng.normal(0.0, 0.15, 4000),
        ]))
        res_pos = proc.detect_adaptive_plateaus(pos_sig)
        assert res_pos["is_fault"] is False
        assert res_pos["num_steps"] == 2
        assert res_pos["mean_0"] == -1.0, (
            f"0g基线应按起转前众数精确等于 -1.0，严禁被峰值后 +7.0 降速残余段拉偏，实际 {res_pos['mean_0']}"
        )

        # 负向测试: 起转前静止 0g 绝大部分为 -1 LSB，80g=-48，160g=-97，降速后未完全停转在 -6.0 LSB 持续 4000 点
        neg_sig = np.round(np.concatenate([
            np.full(3500, -1.0),
            np.linspace(-1.0, -48.0, 2000) + rng.normal(0.0, 0.15, 2000),
            -48.0 + rng.normal(0.0, 0.15, 2000),
            np.linspace(-48.0, -97.0, 2000) + rng.normal(0.0, 0.15, 2000),
            -97.0 + rng.normal(0.0, 0.15, 2000),
            np.linspace(-97.0, -6.0, 6000) + rng.normal(0.0, 0.15, 6000),
            -6.0 + rng.normal(0.0, 0.15, 4000),
        ]))
        res_neg = proc.detect_adaptive_plateaus(neg_sig)
        assert res_neg["is_fault"] is False
        assert res_neg["num_steps"] == 2
        assert res_neg["mean_0"] == -1.0, (
            f"0g基线应按起转前众数精确等于 -1.0，严禁被峰值后 -6.0 降速残余段拉偏，实际 {res_neg['mean_0']}"
        )




