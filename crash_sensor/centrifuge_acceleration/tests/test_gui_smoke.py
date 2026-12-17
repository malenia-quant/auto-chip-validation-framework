"""
单元测试：Centrifuge GUI 5 Tab 结构、多语言切换与 3合1 CAN 盒控制测试
"""

import sys
import os
import pytest
from unittest.mock import patch

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(BASE_DIR, "data_processor"))

# Unload any previously cached conflicting 'gui' from another test package
if 'gui' in sys.modules and not hasattr(sys.modules['gui'], 'CentrifugeGUI'):
    del sys.modules['gui']

import tkinter as tk
from gui import CentrifugeGUI


def test_gui_initialization_and_tabs(tmp_path):
    root = tk.Tk()
    app = CentrifugeGUI(root, data_root=str(tmp_path))

    # 1. 验证 5 个独立 Tab 分页与新命名 (需求 1)
    tab_count = app.notebook.index('end')
    assert tab_count == 5, f"预期 5 个 Tab 分页，实际为 {tab_count}"
    assert "第一次离心机" in app.notebook.tab(0, "text")
    assert "第一次离心机补测" in app.notebook.tab(1, "text")
    assert "第二次离心机性能测试" in app.notebook.tab(2, "text")
    assert "第二次离心机补测" in app.notebook.tab(3, "text")
    assert "系统配置" in app.notebook.tab(4, "text")

    # 2. 验证语言选择控件已按需求 12 移除 (只保留中文界面)
    assert not hasattr(app, "lang_combo")

    # 3. 验证 3合1 CAN 盒开闭状态自动切换 (含未连接拦截与已连接切换)
    with patch("tkinter.messagebox.showinfo"), patch("tkinter.messagebox.showerror") as mock_err:
        # 初始断开
        assert app.can_connected_var.get() is False
        assert "打开CAN盒" in app.btn_toggle_can.cget("text")

        # 未连接 CAN 盒时点击打开 -> 严禁误判为已打开
        with patch.object(app.can_collector, "open_device", return_value=(False, "未检测到 USBCANFD-200U 硬件设备")):
            app._on_toggle_can()
            assert app.can_connected_var.get() is False
            assert "打开CAN盒" in app.btn_toggle_can.cget("text")
            mock_err.assert_called_once()

        # 已连接 CAN 盒时点击打开
        with patch.object(app.can_collector, "open_device", return_value=(True, "USBCANFD-200U 硬件连接成功")):
            app._on_toggle_can()
            assert app.can_connected_var.get() is True
            assert "关闭CAN盒" in app.btn_toggle_can.cget("text")

        # 再次点击关闭释放
        app._on_toggle_can()
        assert app.can_connected_var.get() is False
        assert "打开CAN盒" in app.btn_toggle_can.cget("text")

        # 4. 验证红绿指示灯状态
        assert hasattr(app, "step_c1_cap1_ind")
        assert hasattr(app, "step_c1_run1_ind")
        assert hasattr(app, "step_c1_cap2_ind")
        assert hasattr(app, "step_c1_run2_ind")
        assert hasattr(app, "step_c1_cal_ind")

        app.step_c1_cap1_ind.set_state("running", "运行中")
        assert app.step_c1_cap1_ind.current_state == "running"
        app.step_c1_cap1_ind.set_state("success", "已完成")
        assert app.step_c1_cap1_ind.current_state == "success"

        # 5. 验证硬件采集互锁：CAN盒未连接时禁止启动采集
        app.can_connected_var.set(False)
        with patch("tkinter.messagebox.showwarning") as mock_warn:
            app._start_live_capture("c1_axis1")
            mock_warn.assert_called_once()
            assert app.is_capturing_var.get() is False

        # 6. 修改16: 二次烧录开启 SOC 仅测 160g 单台阶，自定义序列默认值应为 -160 160，固定步长为 160.0
        assert app.c2_custom_seq_var.get() == "-160 160"

        # 7. 验证参数输入控件与变量绑定 (含修改19-第2/4项: 160g 偏离零位 320±5 LSB 阈值)
        assert app.c2_zero_p_var.get() == 35.0
        assert app.c2_zero_n_var.get() == -35.0
        assert app.c2_target_160g_var.get() == 320.0
        assert app.c2_tol_160g_var.get() == 5.0
        assert app.c2_fixed_step_var.get() == 160.0
        # 修复问题9 & 修改19-第4项: 正负阈值、步进、固定步长、自定义序列、160g目标及偏差输入框长度保持一致
        assert app.entry_c2_zero_p.cget('width') == app.entry_c2_zero_n.cget('width')
        assert app.entry_c2_zero_p.cget('width') == app.c2_mode_combo.cget('width')
        assert app.entry_c2_zero_p.cget('width') == app.entry_c2_fixed_step.cget('width')
        assert app.entry_c2_zero_p.cget('width') == app.entry_c2_custom_seq.cget('width')
        assert app.entry_c2_zero_p.cget('width') == app.entry_c2_target_160g.cget('width')
        assert app.entry_c2_zero_p.cget('width') == app.entry_c2_tol_160g.cget('width')

        # 修改18/19: 验证右侧 22 通道 Pass/Fail 矩阵宽度已加宽至 38 (支持完整显示 台阶-零位=净值 公式不裁切)
        assert app.c2_channel_matrix.status_labels[(2, 1)].cget("width") == 38
        assert app.c1_channel_matrix.status_labels[(2, 1)].cget("width") == 38
        assert app._format_step_minus_zero(-327.3, -5.0) == "-327.3-(-5.0)=-322.3"
        assert app._format_step_minus_zero(323.4, 1.2) == "323.4-1.2=322.2"

        # 验证二次 Pass/Fail 独立计数 (与一次完全隔离)
        assert hasattr(app, "stat_c2_today_pass_var")
        assert hasattr(app, "stat_c2_today_fail_var")
        assert hasattr(app, "stat_c2_all_pass_var")
        assert hasattr(app, "stat_c2_all_fail_var")
        today_d = app.date_var.get().strip()
        app.consolidator.upsert_chip_yield_records(
            [{"chip_code": "0000840048", "status": "Pass", "reason": "-"},
             {"chip_code": "0000840043", "status": "Fail", "reason": "超限"}],
            date_str=today_d,
            lot_id="LOT1_Axis1",
            centrifuge_id="Centrifuge2",
        )
        app.refresh_top_yield()
        assert app.stat_c2_today_pass_var.get() == "二次当日PASS: 1"
        assert app.stat_c2_today_fail_var.get() == "二次当日FAIL: 1"
        assert app.stat_c2_all_pass_var.get() == "二次全部PASS: 1"
        assert app.stat_c2_all_fail_var.get() == "二次全部FAIL: 1"
        # 一次统计保持 0，不受二次计数干扰
        assert app.stat_today_pass_var.get() == "当日PASS: 0"
        assert app.stat_today_fail_var.get() == "当日FAIL: 0"

        # 验证浏览框与上下按钮严格齐平不凸出 (真实几何宽度差 <= 2px)
        app.notebook.select(2)  # 切至 Centrifuge2 Tab
        root.update_idletasks()
        assert abs(app.f_c2_a1_file.winfo_reqwidth() - app.btn_cap_c2_a1.winfo_reqwidth()) <= 2 or (
            app.f_c2_a1_file.winfo_reqwidth() <= app.btn_cap_c2_a1.winfo_reqwidth()
        )
        assert abs(app.f_c2_a1_file.winfo_width() - app.btn_cap_c2_a1.winfo_width()) <= 2


        # 8. 验证结构与尺寸需求：
        # (1) 删去系统执行状态条，底部只保留 log 控制台与操作按钮
        assert not hasattr(app, "progress_bar")
        assert not hasattr(app, "lbl_status")
        assert hasattr(app, "console")

        # (2) 窗口最小尺寸适配 1080p 及高分屏，保证底部打开文件夹/批量修改TXT按钮可见 (修改16-第7项)
        assert app.root.minsize() == (1100, 720)

        # (3) 验证需求 1: 第二次离心机步进模式默认值为“自定义序列”
        assert app.c2_step_mode_display_var.get() == "自定义序列"
        assert app.c2_step_mode_var.get() == "custom_sequence"

        # (4) 修复问题10 & 修改16: 四个页面的所有操作按键与重置按键全部统一为 width=36 (含新增 ID Check 与 160g 一次测试按钮)
        all_main_buttons = [
            app.btn_cap_c1_a1, app.btn_c1_idcheck_a1, app.btn_c1_run_a1,
            app.btn_cap_c1_a2, app.btn_c1_idcheck_a2, app.btn_c1_run_a2,
            app.btn_c1_run_cal, app.btn_c1_clear,
            app.btn_cap_c1_rw, app.btn_c1_run_rw, app.btn_c1_rw_clear,
            app.btn_cap_c2_a1, app.btn_c2_idcheck_a1, app.btn_c2_run_a1,
            app.btn_cap_c2_a2, app.btn_c2_idcheck_a2, app.btn_c2_run_a2,
            app.btn_c2_run, app.btn_c2_export, app.btn_c2_clear,
            app.btn_cap_c2_rw, app.btn_c2_run_rw, app.btn_c2_rw_clear,
        ]
        for btn in all_main_buttons:
            assert btn.cget("width") == 36, f"按钮 {btn} 宽度应为 36，实际为 {btn.cget('width')}"

        # (5) 验证需求 4: 顶部 CAN 盒右侧良率统计变量
        assert hasattr(app, "stat_today_pass_var")
        assert hasattr(app, "stat_today_fail_var")
        assert hasattr(app, "stat_all_pass_var")
        assert hasattr(app, "stat_all_fail_var")

        # (6) 验证需求 5 & 7: 4个测试页面均有 22 通道工装器件矩阵
        assert hasattr(app, "c1_channel_matrix")
        assert hasattr(app, "c1_rw_channel_matrix")
        assert hasattr(app, "c2_channel_matrix")
        assert hasattr(app, "c2_rw_channel_matrix")

        # (7) 修复问题10: 通道标法严格为 text=f"{tag_l}"，不得写入“待机”
        lbl_text = app.c1_channel_matrix.status_labels[(2, 1)].cget("text")
        assert lbl_text == "1(0*121)", f"预期为纯标号 1(0*121)，实际为 {lbl_text}"
        assert "待机" not in lbl_text

        # 9. 验证批次号与收尾自增逻辑 (需求 10)：
        # (1) 批次号标签与初始默认值
        assert app.lbl_lot.cget("text") == "批次号LOT:"
        assert app.lot_var.get() == "1"

        # (2) 合流完成不自增 LOT (保持为 1)
        app._c1_on_consolidation_done(normal=[], rework=[], abnormal=[])
        assert app.lot_var.get() == "1"

        # (3) 验证矩阵在状态更新后显示数据，在“重置清空数据”后纯净清空且不写待机
        app.c1_channel_matrix.set_channel_status(2, 1, "pass", "902830", 852.1)
        lbl_after_pass = app.c1_channel_matrix.status_labels[(2, 1)].cget("text")
        assert "902830" in lbl_after_pass
        assert "852.1" in lbl_after_pass

        # 点击重置清空按钮，LOT+1 且矩阵所有单元格重置为原始纯标号
        app.c1_proc2_axis1_path_var.set("dummy_p2_a1.csv")
        app.c1_proc2_axis2_path_var.set("dummy_p2_a2.csv")
        app._c1_clear_paths()
        assert app.lot_var.get() == "2"
        assert app.c1_proc2_axis1_path_var.get() == ""
        assert app.c1_proc2_axis2_path_var.get() == ""
        lbl_after_reset = app.c1_channel_matrix.status_labels[(2, 1)].cget("text")
        assert lbl_after_reset == "1(0*121)"
        assert "待机" not in lbl_after_reset

        # (4) 所有核心按键均保持 normal 可点击状态，且包含独立批量修改寄存器TXT按钮
        for btn in [app.btn_c1_run_a1, app.btn_c1_run_a2, app.btn_c1_run_cal, app.btn_cap_c1_a1, app.btn_cap_c1_a2]:
            assert str(btn.cget("state")) == "normal"

        assert hasattr(app, "btn_batch_patch_reg")
        assert "批量修改寄存器TXT" in app.btn_batch_patch_reg.cget("text")
        from gui import RegisterPatchDialog
        dlg = RegisterPatchDialog(app)
        # 修改16-第8项 & 修改19-第1项: 批量修改寄存器TXT弹窗默认加载二次烧录预设 (3D D1 关闭慢偏 + 图3全套默认寄存器)
        assert dlg.minsize() == (1200, 720)
        assert dlg.burn_preset_var.get() == "burn2"
        for token in ("3D D1", "64 03", "63 E8", "5E 07", "5D DF", "40 24", "3F 82", "3A 24", "39 0E", "33 10", "69 -5 >=10"):
            assert token in dlg.txt_rules.get("1.0", tk.END)
            assert token in dlg.txt_extra_rules.get("1.0", tk.END)
        # 验证切换到三次烧录预设 (开启慢偏出货) 时 3D 自动切换为 F1
        dlg.burn_preset_var.set("burn3")
        dlg._apply_burn_preset()
        assert "3D F1" in dlg.txt_rules.get("1.0", tk.END)
        assert "3D F1" in dlg.txt_extra_rules.get("1.0", tk.END)
        # 切回二次烧录预设验证 per_chip 回退参数
        dlg.burn_preset_var.set("burn2")
        dlg._apply_burn_preset()
        dlg.selected_files = [__file__]
        dlg.mode_var.set("per_chip")
        dlg.config_dir_var.set("")
        params = dlg._collect_patch_params()
        assert params is not None
        g_upd, pc_dir, _, _ = params
        assert pc_dir is None
        assert g_upd.get("3a") == "24"
        assert g_upd.get("3d") == "D1"
        assert g_upd.get("69") == "-5 >=10"
        dlg.destroy()

        # 验证底部新增“对称归零重算TXT”按钮与独立弹窗 SymmetricRecalcRegisterDialog
        assert hasattr(app, "btn_symmetric_recalc_reg")
        assert "对称归零重算TXT" in app.btn_symmetric_recalc_reg.cget("text")
        from gui import SymmetricRecalcRegisterDialog
        sym_dlg = SymmetricRecalcRegisterDialog(app)
        assert sym_dlg.minsize() == (1060, 660)
        assert sym_dlg.export_csv_var.get() is True
        assert sym_dlg.in_place_var.get() is False

        # 构造一个测试 TXT，走弹窗预览与批量执行链路 (mock os.startfile 避免弹出资源管理器)
        sample_txt = tmp_path / "000035810099-after-calibration.txt"
        sample_txt.write_text(
            "3d F1\n69 12\n5b 58\n5a 0A\n58 C2\n57 56\n55 00\n54 00\n",
            encoding="utf-8",
        )
        sym_dlg._add_files([str(sample_txt)])
        assert len(sym_dlg.selected_files) == 1
        sym_dlg._preview_first()
        preview_content = sym_dlg.txt_preview.get("1.0", tk.END)
        assert "5870" in preview_content
        assert "10127" in preview_content

        with patch("os.startfile"):
            sym_dlg._execute_batch_recalc()
        out_sym_dir = tmp_path / "symmetric-recalc"
        out_sym_file = out_sym_dir / "000035810099-after-calibration.txt"
        assert out_sym_file.exists()
        assert "5a 70" in out_sym_file.read_text(encoding="utf-8")
        assert "69 12" in out_sym_file.read_text(encoding="utf-8")
        csv_files = list(out_sym_dir.glob("Symmetric_Recalc_Summary_*.csv"))
        assert len(csv_files) == 1
        sym_dlg.destroy()

        # 验证 C2 专用的 160g 单台阶处理器不干扰 C1 的 2 台阶 (80/160g) 配置
        c2_proc = app._build_c2_processor()
        assert c2_proc.expected_step_counts == (1,)
        assert app.cent_processor.expected_step_counts == (2,)

        # 修改16-第2项: 验证 _on_id_check_done 在 ID 有器件时置为绿灯 Pass (正常)，空载置为黄灯，不做台阶检查
        mock_slots = {
            0: {"is_valid": True, "device_code_11": "000035810005", "status_msg": "正常"},
            1: {"is_valid": False, "status_msg": "空载通道 (无器件)"},
        }
        app._on_id_check_done(
            centrifuge_id="Centrifuge1",
            axis="Axis1",
            parsed_slots=mock_slots,
            id_ind=app.step_c1_id1_ind,
            matrix=app.c1_channel_matrix,
            valid_cnt=1,
            empty_cnt=21,
            err_cnt=0,
            id_csv="mock_idcheck.csv",
        )
        assert app.step_c1_id1_ind.current_state == "success"
        # Slot 0 = Board 1 Sensor 1 (a1)
        lbl_a1 = app.c1_channel_matrix.status_labels[(1, 1)]
        assert "810005" in lbl_a1.cget("text")
        assert "正常" in lbl_a1.cget("text")
        assert lbl_a1.cget("bg") == "#2E7D32"

        # (5) 修改16 261127-第3项: 第一次修调烧录取消四台阶，仅保留 2 (80/160g)
        assert hasattr(app, "c1_proc2_axis1_path_var")
        assert hasattr(app, "c1_proc2_axis2_path_var")
        assert hasattr(app, "c1_expected_steps_combo")
        assert hasattr(app, "cfg_expected_steps_var")
        combo_vals = tuple(app.c1_expected_steps_combo.cget("values"))
        assert combo_vals == ("2 (80/160g)",)
        assert app.cent_processor.expected_step_counts == (2,)

        app.cfg_expected_steps_var.set("2 (80/160g)")
        app._on_expected_steps_changed()
        assert app.cent_processor.expected_step_counts == (2,)

        # 修改16-第5项: 验证实时采集启动时立即绑定实时 CSV 路径 (无需先停止采集即可直接 ID Check)
        import threading
        app.can_connected_var.set(True)
        gate = threading.Event()

        def _fake_capture(**kwargs):
            gate.wait(timeout=2.0)
            return os.path.abspath(os.path.join(kwargs["target_dir"], kwargs["target_filename"]))

        with patch.object(app.can_collector, "capture", side_effect=_fake_capture) as mock_cap:
            app._start_live_capture("c1_axis1")
            bound_csv = app.c1_axis1_path_var.get()
            assert bound_csv.endswith(".csv")
            assert app.c1_mode_a["axis1_file"] == bound_csv
            assert app.active_capture_csv_path == bound_csv
            assert app.is_capturing_var.get() is True
            gate.set()
        # 还原采集状态并验证 Centrifuge2 同步支持实时采集即刻绑定 CSV (无需中途停止即可 ID Check)
        app.is_capturing_var.set(False)
        app.active_capture_key = None
        app.active_capture_csv_path = ""
        gate2 = threading.Event()
        with patch.object(app.can_collector, "capture", side_effect=lambda **kw: (gate2.wait(timeout=2.0), os.path.abspath(os.path.join(kw["target_dir"], kw["target_filename"])))[1]):
            app._start_live_capture("c2_axis1")
            bound_c2_csv = app.c2_axis1_path_var.get()
            assert bound_c2_csv.endswith(".csv")
            assert app.c2_mode_a["axis1_file"] == bound_c2_csv
            assert app.active_capture_csv_path == bound_c2_csv
            assert app.is_capturing_var.get() is True
            gate2.set()
        app.is_capturing_var.set(False)
        app.active_capture_key = None
        app.active_capture_csv_path = ""

        # 验证三类按钮独立 Pass 判定互不混淆:
        # (a) 单轴数据解析按钮: 有台阶即可 Pass，无台阶才 Fail，且不改写顶部双轴合流良率
        app._c1_on_axis1_done(
            axis_matrix_slots={
                0: {"state": "pass", "dev_code": "000035810005", "val": 99.2, "num_steps": 1},
            },
            pass_cnt=1,
            fail_cnt=0,
            empty_cnt=21,
        )
        assert app.step_c1_run1_ind.current_state == "success"
        lbl_a1_parse = app.c1_channel_matrix.status_labels[(1, 1)]
        assert "99.2" in lbl_a1_parse.cget("text")
        assert lbl_a1_parse.cget("bg") == "#2E7D32"
        assert app.stat_today_pass_var.get() == "当日PASS: 0"

        # (b) 若单轴解析存在无台阶 Fail 通道，指示灯应报 error 且该通道红灯显示“无台阶”
        app._c1_on_axis2_done(
            axis_matrix_slots={
                0: {"state": "fail", "dev_code": "000035810005", "val": "无台阶", "num_steps": 0},
            },
            pass_cnt=0,
            fail_cnt=1,
            empty_cnt=21,
        )
        assert app.step_c1_run2_ind.current_state == "error"
        lbl_a2_parse = app.c1_channel_matrix.status_labels[(1, 1)]
        assert "无台阶" in lbl_a2_parse.cget("text")
        assert lbl_a2_parse.cget("bg") == "#C62828"

        # (c) 双轴合流右图严格按 Axis2 位置图摆放，严禁仅 Axis1 存在的器件(如 840091)覆盖 Axis2 同工位器件(840065)
        app._c1_on_consolidation_done(
            normal=[{"供电板编号": 2, "通道编号": 4, "芯片编号_HEX": "000035840065", "Span": 202.0}],
            rework=[{"供电板编号": 2, "通道编号": 4, "芯片编号_HEX": "000035840091", "缺失轴向": "Axis2"}],
            abnormal=[],
            axis2_chips_pos={"000035840065": (2, 4)},
        )
        lbl_b2s4 = app.c1_channel_matrix.status_labels[(2, 4)]
        assert "840065" in lbl_b2s4.cget("text")
        assert "840091" not in lbl_b2s4.cget("text")
        assert lbl_b2s4.cget("bg") == "#2E7D32"

    root.destroy()

    # 验证 LOT 缓存持久化: 前面 LOT2 已完成双轴合流标定，重新打开程序后自动推进为 3 (绝不重置回 1)
    root2 = tk.Tk()
    app2 = CentrifugeGUI(root2, data_root=str(tmp_path))
    assert app2.lot_var.get() == "3", f"重启后 LOT 应自动恢复并推进为 3，实际为 {app2.lot_var.get()}"
    root2.destroy()

