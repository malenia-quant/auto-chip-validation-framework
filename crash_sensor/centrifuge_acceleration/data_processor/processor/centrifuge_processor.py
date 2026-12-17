"""
CrashSensor 离心机动态数据处理引擎 (高鲁棒工业版)
1. PSI5 错误码过滤：大于 +480 或小于 -480 视为错误码，计算台阶时自动忽略，同时记录错误码与死机统计
2. 异常跳变与共振重启拦截：平台内跨度或异常跳变 Span > 100 视为错误跳变 (Fail)，严禁作为正确台阶；
   自动识别 120g 附近共振引发的器件重启、骤降归零或持续输出错误码死机
3. 向量化 O(N) 自适应多台阶检测：支持 1/2/4/8+ 任意阶梯与 10 万+ 点实测波形，合并被毛刺切碎的同级台阶
4. 双轴 (Axis1 + Axis2) 合流解析、阶梯排序拼接、线性拟合与非线性度分析
5. 完整过程图生成：纵坐标为码值 (LSB)，横坐标为点的个数 (Sample Points)
"""

import os
import configparser
from typing import Dict, List, Optional, Tuple, Any
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")  # 非交互式后端
import matplotlib.pyplot as plt

# 配置中文字体与负号显示，避免过程图中文坐标轴乱码
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


class CentrifugeProcessor:
    """
    离心机双轴数据处理器
    1. 错误码过滤与鲁棒台阶提取：自动忽略 |code| > 480 的错误码，对有效数据进行自适应多台阶检测。
    2. 异常跳变与共振重启门禁：Span > 100 判定为错误跳变 (Fail)，绝不误判为正确台阶。
    3. 双轴合流：合并 Axis1 与 Axis2 原始波形与稳态阶梯，按码值升序拼接生成双轴阶梯序列。
    4. 过程图与报表输出：纵坐标=码值 (LSB)，横坐标=点的个数 (Sample Points)。
    """

    def __init__(
        self,
        config_path: Optional[str] = None,
        discard_frames: int = 30,
        steady_points_max: int = 0,  # 0 表示不限制固定点数，自适应提取稳态区间全量数据 (需求 3)
        min_length: int = 8,
        step_threshold: float = 100.0,  # 阶跃突变检测阈值
        zero_division_p: float = 30.0,
        zero_division_n: float = -30.0,
        window_size: int = 5,
        valid_code_limit: float = 480.0,  # |code| > 480 视为 PSI5 错误码 (<=0 表示关闭过滤)
        max_jump_span: float = 100.0,     # Span / 异常跳变 > 100 视为 Fail，不能作为正确台阶
        expected_step_counts: Optional[Tuple[int, ...]] = None,  # 如 (4,), (2,), (2, 4); None/空表示不限制
    ):
        self.discard_frames = discard_frames
        self.steady_points_max = steady_points_max
        self.min_length = min_length
        self.step_threshold = step_threshold
        self.zero_division_p = zero_division_p
        self.zero_division_n = zero_division_n
        self.window_size = window_size
        self.valid_code_limit = valid_code_limit
        self.max_jump_span = max_jump_span
        self.expected_step_counts: Tuple[int, ...] = tuple(expected_step_counts) if expected_step_counts else ()

        if config_path and os.path.exists(config_path):
            self._load_config(config_path)

    @staticmethod
    def parse_expected_step_counts(raw_val: Any) -> Tuple[int, ...]:
        """解析预期台阶数配置 (修复问题14: 取消兼容，4台阶严格要求4、2台阶严格要求2，不互相兼容)"""
        if raw_val is None:
            return ()
        if isinstance(raw_val, (int, float)):
            iv = int(raw_val)
            return (iv,) if iv > 0 else ()
        if isinstance(raw_val, (list, tuple, set)):
            vals = sorted({int(x) for x in raw_val if int(x) > 0})
            return (max(vals),) if vals else ()
        s = str(raw_val).strip()
        if not s or s == "0":
            return ()
        out = []
        for tok in s.replace("，", ",").replace("或", ",").replace(" ", ",").split(","):
            tok = tok.strip()
            if tok.isdigit() and int(tok) > 0:
                out.append(int(tok))
        return (max(out),) if out else ()

    def _load_config(self, config_path: str):
        cfg = configparser.ConfigParser()
        cfg.read(config_path, encoding="utf-8")
        if "Calibration" in cfg:
            self.discard_frames = cfg.getint("Calibration", "discard_frames", fallback=self.discard_frames)
            self.steady_points_max = cfg.getint("Calibration", "steady_points_max", fallback=self.steady_points_max)
            self.step_threshold = cfg.getfloat("Calibration", "step_threshold_lsb", fallback=self.step_threshold)
            self.valid_code_limit = cfg.getfloat("Calibration", "valid_code_limit", fallback=self.valid_code_limit)
            self.max_jump_span = cfg.getfloat("Calibration", "max_jump_span_lsb", fallback=self.max_jump_span)
            raw_steps = cfg.get("Calibration", "expected_step_counts", fallback="")
            if raw_steps:
                self.expected_step_counts = self.parse_expected_step_counts(raw_steps)

    @staticmethod
    def _vectorized_rolling_mean_std(arr: np.ndarray, window: int) -> Tuple[np.ndarray, np.ndarray]:
        """O(N) 向量化中心滑动均值与滑动标准差"""
        n = len(arr)
        w = max(3, min(window, n))
        if w % 2 == 0:
            w = max(3, w - 1)
        pad = w // 2
        padded = np.pad(arr, (pad, pad), mode="edge")
        csum = np.empty(len(padded) + 1, dtype=np.float64)
        csum[0] = 0.0
        np.cumsum(padded, out=csum[1:])
        csum2 = np.empty(len(padded) + 1, dtype=np.float64)
        csum2[0] = 0.0
        np.cumsum(padded * padded, out=csum2[1:])

        mean = (csum[w:] - csum[:-w]) / w
        var = (csum2[w:] - csum2[:-w]) / w - mean * mean
        std = np.sqrt(np.maximum(var, 0.0))
        return mean, std

    @staticmethod
    def _vectorized_step_delta(arr: np.ndarray, half: int) -> np.ndarray:
        """
        O(N) 计算每个采样点左右相邻 half 窗口均值之差:
        delta[i] = |mean(arr[i : i+half]) - mean(arr[i-half : i])|
        对平缓台阶接近 0，对阶跃爬坡与离心机缓慢降速斜坡均高度敏感。
        """
        n = len(arr)
        h = max(2, min(half, max(2, n // 4)))
        padded = np.pad(arr, (h, h), mode="edge")
        csum = np.empty(len(padded) + 1, dtype=np.float64)
        csum[0] = 0.0
        np.cumsum(padded, out=csum[1:])

        left_mean = (csum[h : h + n] - csum[0:n]) / h
        right_mean = (csum[2 * h : 2 * h + n] - csum[h : h + n]) / h
        return np.abs(right_mean - left_mean)

    @staticmethod
    def _max_consecutive_true(mask: np.ndarray) -> int:
        """O(N) 统计布尔数组中连续 True 的最大长度"""
        if len(mask) == 0 or not np.any(mask):
            return 0
        padded = np.concatenate(([False], mask, [False]))
        diff = np.diff(padded.astype(np.int8))
        starts = np.where(diff == 1)[0]
        ends = np.where(diff == -1)[0]
        return int(np.max(ends - starts)) if len(starts) > 0 else 0

    @staticmethod
    def _robust_trimmed_mean(seg: np.ndarray) -> float:
        """抗单点离群毛刺的稳健均值 (基于中位数与 MAD 过滤极端点)"""
        if len(seg) == 0:
            return 0.0
        if len(seg) < 10:
            return float(np.mean(seg))
        med = float(np.median(seg))
        mad = float(np.median(np.abs(seg - med)))
        tol = max(4.0, 3.5 * 1.4826 * mad)
        inliers = seg[np.abs(seg - med) <= tol]
        if len(inliers) >= max(3, len(seg) // 2):
            return float(np.mean(inliers))
        return float(np.mean(seg))

    @staticmethod
    def _robust_zero_mode(seg: np.ndarray) -> float:
        """
        0g 零位众数 (Mode) 计算:
        传感器输出为 10-bit 离散整数码值，静止 0g 段绝大部分点为同一整数 (如全为 -1)，
        按众数提取 0g 零位可彻底免疫上电暂态、起转边缘点及偶发毛刺对均值的拉偏。
        若出现多个频率相同的众数，优先选取最接近中位数的整数。
        """
        if len(seg) == 0:
            return 0.0
        rounded = np.rint(seg).astype(np.int64)
        vals, counts = np.unique(rounded, return_counts=True)
        max_cnt = int(np.max(counts))
        top_vals = vals[counts == max_cnt]
        if len(top_vals) == 1:
            return float(top_vals[0])
        med = float(np.median(seg))
        best = min(top_vals, key=lambda v: (abs(float(v) - med), abs(float(v))))
        return float(best)

    def _find_poweron_settle_index(self, arr: np.ndarray) -> int:
        """
        修改19-第3项: 过滤最开始上电不稳定期的大幅跳变与暂态毛刺。
        仅扫描波形最开头的一小段上电启动窗，检测是否存在上电初始大跳变/剧烈抖动；
        若开头确实存在不稳定跳变且随后进入稳定 0g 区间，返回稳定起点的索引以剔除上电暂态，
        既防止误触发 Span>100 跳变 Fail，又确保 0g 零位均值不受上电跳变污染。
        若开头本身已稳定 (或波形无 0g 启动段)，返回 0 不做多余裁切。
        """
        n = len(arr)
        if n < 30:
            return 0

        if n >= 2000:
            max_scan = min(2500, max(80, int(n * 0.08)))
            win = min(40, max(12, max_scan // 25))
        else:
            max_scan = min(120, max(15, int(n * 0.18)))
            win = min(12, max(5, max_scan // 4))

        if max_scan <= win + 2:
            return 0

        def _is_settled_zero_window(seg: np.ndarray) -> bool:
            med = float(np.median(seg))
            if abs(med) >= 45.0:
                return False
            ptp = float(np.max(seg) - np.min(seg))
            if ptp > 12.0:
                return False
            if float(np.std(seg)) > 4.0:
                return False
            if len(seg) > 1 and float(np.max(np.abs(np.diff(seg)))) > 10.0:
                return False
            return True

        # 如果开头首个窗口本身已处于稳定 0g 状态，且窗口内没有相对后续稳定零位的显著偏移，则无需裁切
        first_win = arr[:win]
        if _is_settled_zero_window(first_win):
            # 额外复核开头首个窗口与稍后稳定零位是否存在明显上电台阶漂移 (例如上电初始卡在 +25 后跳回 0)
            later_start = min(max_scan - win, max(win, win * 2))
            later_win = arr[later_start : later_start + win]
            if _is_settled_zero_window(later_win):
                if abs(float(np.median(first_win)) - float(np.median(later_win))) <= 6.0:
                    return 0
            else:
                return 0

        # 开头存在上电不稳定跳变或暂态漂移，向后搜索首个稳定 0g 窗口
        step = 5 if n >= 2000 else 1
        found_idx = -1
        for i in range(1, max_scan - win + 1, step):
            if _is_settled_zero_window(arr[i : i + win]):
                # 若使用步长 5，回退精定位首个稳定点
                if step > 1:
                    exact = i
                    for j in range(max(1, i - step + 1), i):
                        if _is_settled_zero_window(arr[j : j + win]):
                            exact = j
                            break
                    found_idx = exact
                else:
                    found_idx = i
                break

        if found_idx <= 0:
            return 0

        # 在首个稳定点后附加少量稳定裕量 (确保仍处于稳定 0g 区间内，绝不越界切入加速段)
        margin = min(max(3, self.discard_frames // 2), max(0, (max_scan - found_idx - win) // 2))
        if margin > 0 and _is_settled_zero_window(arr[found_idx + margin : found_idx + margin + win]):
            return int(found_idx + margin)
        return int(found_idx)

    def detect_adaptive_plateaus(self, series: np.ndarray) -> Dict[str, Any]:
        """
        高鲁棒自适应多段阶跃与稳态平台提取核心算法 (向量化 O(N)):
        1. 错误码过滤 (|code| > 480):
           - 将 > +480 或 < -480 的 PSI5 错误/复位/状态码 (如 487, 496, 508, -496, -500) 暂时忽略，
             避免其撑大动态范围、切碎平台或掩盖第 4 台阶；
           - 同步统计错误码总数与最长连续错误码段，若出现长时间持续错误码 (如共振后死机锁死在 500)，判定 Fail。
        2. 异常跳变与共振重启门禁 (Span > 100 视为错误跳变 Fail):
           - 校验有效序列相邻点跳变与短窗峰峰值跨度，若超过 max_jump_span (默认 100 LSB)，标记 Fail；
           - 校验长时序共振骤降重启 (例如 120g 处突然从 +75 骤降归零或反转漂移)；
           - 每个候选台阶严格校验内部有效码值跨度 (max - min <= 100)，超限立即剔除并标记 Fail，绝不视为正确台阶。
        3. 同级台阶智能缝合：
           - 将同一加速平台因轻微抖动被拆开的两段 (如 -24.3 与 -24.8、-27.2 与 -27.2) 自动缝合为 1 个完整台阶。
        4. 全覆盖无崩溃分区：
           - 彻底修复旧版 `pos_nonzero.index(p)` 在阈值边界抛出 `is not in list` 的异常。
        """
        result: Dict[str, Any] = {
            "plateaus": [],
            "nonzero_plateaus": [],
            "step_means_pos": [],
            "step_means_neg": [],
            "num_steps": 0,
            "mean_160_pos": None,
            "mean_160_neg": None,
            "mean_80_pos": None,
            "mean_80_neg": None,
            "mean_0": None,
            "error_code_count": 0,
            "max_consecutive_errors": 0,
            "max_valid_jump": 0.0,
            "poweron_trimmed_points": 0,
            "is_fault": False,
            "fault_reasons": [],
        }

        if series is None or len(series) < self.min_length:
            return result

        raw_arr = np.asarray(series, dtype=np.float64)
        finite_mask = np.isfinite(raw_arr)
        raw_arr = raw_arr[finite_mask]
        n_total = len(raw_arr)
        if n_total < self.min_length:
            return result

        # 1. 过滤 PSI5 错误码 (大于 +480 或小于 -480)
        if self.valid_code_limit and self.valid_code_limit > 0:
            err_mask = (raw_arr > self.valid_code_limit) | (raw_arr < -self.valid_code_limit)
            valid_mask = ~err_mask
        else:
            err_mask = np.zeros(n_total, dtype=bool)
            valid_mask = np.ones(n_total, dtype=bool)

        err_count = int(np.sum(err_mask))
        max_consec_err = self._max_consecutive_true(err_mask)
        result["error_code_count"] = err_count
        result["max_consecutive_errors"] = max_consec_err

        # 判定器件是否持续锁死在错误码 (例如共振后一直输出 ~500 死机)
        if n_total >= 2000 and (
            max_consec_err >= max(2000, int(n_total * 0.12))
            or (err_count / n_total) > 0.35
        ):
            result["is_fault"] = True
            result["fault_reasons"].append(
                f"器件持续输出错误码(共{err_count}点, 最长连续{max_consec_err}点, |码值|>{self.valid_code_limit:g}), 疑似共振死机/重启"
            )

        orig_indices = np.where(valid_mask)[0]
        arr = raw_arr[valid_mask]
        n = len(arr)
        if n < self.min_length:
            result["is_fault"] = True
            result["fault_reasons"].append(f"剔除错误码后有效数据不足({n}点)")
            return result

        # 1b. 修改19-第3项: 过滤最开始上电不稳定期的大幅跳变 (避免上电暂态误判跳变 Fail 或污染 0g 零位均值)
        poweron_trim = self._find_poweron_settle_index(arr)
        if poweron_trim > 0 and (n - poweron_trim) >= self.min_length:
            arr = arr[poweron_trim:]
            orig_indices = orig_indices[poweron_trim:]
            n = len(arr)
            result["poweron_trimmed_points"] = int(poweron_trim)

        # 2. 有效序列异常跳变检测 (Span > 100 视为错误跳变 Fail)
        valid_diffs = np.abs(np.diff(arr))
        max_single_jump = float(np.max(valid_diffs)) if len(valid_diffs) > 0 else 0.0
        result["max_valid_jump"] = max_single_jump

        if self.max_jump_span and self.max_jump_span > 0 and max_single_jump > self.max_jump_span:
            result["is_fault"] = True
            result["fault_reasons"].append(
                f"有效码值发生异常跳变(单步跳变={max_single_jump:.1f} > {self.max_jump_span:g} LSB)"
            )

        # 长波形共振骤降重启检测:
        # 正常离心机降速斜坡极其缓慢 (~0.002~0.02 LSB/点)，若在很短窗口(<=200有效点)内出现大幅骤降/跳变
        # (例如在 120g 处器件重启导致码值从 +75 瞬间跌回 0 或反号)，直接识别为共振重启异常
        if n >= 2000:
            win_j = 50
            if n > win_j:
                # 利用下采样分块检查局部短窗峰峰值 Span (O(N/25) 极速)
                stride = 25
                n_chunks = (n - win_j) // stride + 1
                max_short_span = 0.0
                for ci in range(n_chunks):
                    cs = ci * stride
                    seg_w = arr[cs : cs + win_j]
                    sp = float(np.max(seg_w) - np.min(seg_w))
                    if sp > max_short_span:
                        max_short_span = sp
                if max_short_span > result["max_valid_jump"]:
                    result["max_valid_jump"] = max_short_span
                if self.max_jump_span and self.max_jump_span > 0 and max_short_span > self.max_jump_span:
                    result["is_fault"] = True
                    msg = f"短窗({win_j}点)码值异常跳变(Span={max_short_span:.1f} > {self.max_jump_span:g} LSB)"
                    if msg not in result["fault_reasons"]:
                        result["fault_reasons"].append(msg)

            # 检测伴随错误码爆发后的器件骤降归零/重启 (如 Image 4: +75 -> 508 -> 0, 或 Image 5: +75 -> 508 -> +25 -> -60)
            if err_count >= 10:
                # 1) 检测任意 100 点窗口内跨错误码或单点发生的骤降 (如 +75 突降为 0 或 +25)
                cliff_locs = np.where(np.abs(np.diff(arr)) >= 35.0)[0]
                gap_locs = np.where(np.diff(orig_indices) >= 3)[0]
                check_locs = np.unique(np.concatenate([cliff_locs, gap_locs]))
                for loc in check_locs:
                    if orig_indices[loc] < int(n_total * 0.03) or orig_indices[loc] > int(n_total * 0.97):
                        continue
                    before_seg = arr[max(0, loc - 150) : loc + 1]
                    after_seg = arr[loc + 1 : min(n, loc + 151)]
                    if len(before_seg) >= 20 and len(after_seg) >= 20:
                        m_bef = float(np.median(before_seg))
                        m_aft = float(np.median(after_seg))
                        drop_mag = abs(m_bef - m_aft)
                        # 若突变前已处于高加速度区(|m_bef|>=35)，之后骤降幅度 >= 30 LSB 且跌至原幅值 65% 以下
                        if abs(m_bef) >= 35.0 and drop_mag >= 30.0 and abs(m_aft) < abs(m_bef) * 0.65:
                            result["is_fault"] = True
                            result["fault_reasons"].append(
                                f"中段异常骤降({m_bef:.1f} -> {m_aft:.1f} LSB)，疑似120g共振导致器件重启"
                            )
                            break

                # 2) 单轴长时序伴随错误码出现明显正负双极漂移 (如 +75 重启后降速漂移至 -60，峰谷跨度 > 100)
                p_hi = float(np.percentile(arr, 99.5))
                p_lo = float(np.percentile(arr, 0.5))
                if p_hi >= 35.0 and p_lo <= -35.0 and (p_hi - p_lo) > (self.max_jump_span or 100.0):
                    result["is_fault"] = True
                    msg_bp = f"伴随错误码出现正负双极漂移(+{p_hi:.1f} / {p_lo:.1f} LSB, 跨度={p_hi - p_lo:.1f})，疑似共振重启零偏漂移"
                    if msg_bp not in result["fault_reasons"]:
                        result["fault_reasons"].append(msg_bp)

        # 3. 计算有效数据动态范围 (不受 >480 错误码污染)
        sig_range = float(np.percentile(arr, 99.5) - np.percentile(arr, 0.5))
        if sig_range < 1e-6:
            sig_range = float(np.max(arr) - np.min(arr))

        if sig_range < 2.0:
            m = float(np.mean(arr))
            p_info = {
                "start": int(orig_indices[0]),
                "end": int(orig_indices[-1] + 1),
                "c_start": 0,
                "c_end": n,
                "count": n,
                "mean": m,
                "std": float(np.std(arr)),
                "span": float(np.max(arr) - np.min(arr)),
                "abs_mean": abs(m),
                "stage": "0g" if abs(m) < 5.0 else "160g",
                "step_num": 0 if abs(m) < 5.0 else 1,
            }
            result["plateaus"] = [p_info]
            if p_info["stage"] == "0g":
                result["mean_0"] = m
            else:
                result["nonzero_plateaus"] = [p_info]
                result["num_steps"] = 1
                if m > 0:
                    result["mean_160_pos"] = m
                    result["step_means_pos"] = [m]
                else:
                    result["mean_160_neg"] = m
                    result["step_means_neg"] = [m]
            if self.expected_step_counts and result["num_steps"] not in self.expected_step_counts:
                exp_desc = "或".join(str(c) for c in self.expected_step_counts)
                result["is_fault"] = True
                result["fault_reasons"].append(
                    f"合理台阶数不符(实测{result['num_steps']}个，要求{exp_desc}个合理台阶)，数据异常 Fail"
                )
            return result

        # 4. 自适应窗口尺寸与底噪估计 (修改16 261201-第6项: 适配短旋转时间/短稳态平台，防止 80g 短台阶被过宽窗口吞噬)
        if n >= 2000:
            w_smooth = max(7, min(25, (n // 2500) * 2 + 1))
            half_delta = max(25, min(140, n // 450))
            std_win = max(15, min(81, (n // 1200) * 2 + 1))
            # 允许短旋转时间的稳态平台低至 ~0.8% 总长度 (如 5 万点中 1000~2000 点的 80g 台阶)
            min_block_len = max(self.min_length, min(350, int(n * 0.008)))
        else:
            w_smooth = max(3, min(self.window_size, n))
            half_delta = max(3, min(15, n // 35))
            std_win = max(5, min(11, n // 20))
            min_block_len = self.min_length

        smoothed, _ = self._vectorized_rolling_mean_std(arr, w_smooth)
        _, rolling_std = self._vectorized_rolling_mean_std(smoothed, std_win)
        step_delta = self._vectorized_step_delta(smoothed, half_delta)

        diffs = np.abs(np.diff(arr))
        mad_sigma = float(np.median(diffs)) / 0.6745 / np.sqrt(2.0) if len(diffs) > 0 else 0.5
        low_std_sigma = float(np.percentile(rolling_std, 20))
        noise_sigma = max(0.5, mad_sigma, low_std_sigma)

        # 5. 尺度不变稳态掩码
        if n >= 2000:
            delta_thresh = max(0.45, 6.0 * noise_sigma / np.sqrt(half_delta), 0.0055 * sig_range)
            std_thresh = max(3.5, 4.5 * noise_sigma, 0.028 * sig_range)
        else:
            delta_thresh = max(2.5, 5.0 * noise_sigma / np.sqrt(half_delta), 0.015 * sig_range)
            std_thresh = max(6.5, 4.5 * noise_sigma, 0.035 * sig_range)

        is_steady = (step_delta < delta_thresh) & (rolling_std < std_thresh)

        # 6. 向量化提取连续稳态区间
        padded_flag = np.concatenate(([False], is_steady, [False]))
        transitions = np.diff(padded_flag.astype(np.int8))
        starts = np.where(transitions == 1)[0]
        ends = np.where(transitions == -1)[0]

        raw_blocks: List[Tuple[int, int]] = []
        for s_idx, e_idx in zip(starts, ends):
            if (e_idx - s_idx) >= min_block_len:
                raw_blocks.append((int(s_idx), int(e_idx)))

        if not raw_blocks:
            relaxed_steady = (step_delta < delta_thresh * 2.5) & (rolling_std < std_thresh * 2.5)
            padded_flag = np.concatenate(([False], relaxed_steady, [False]))
            transitions = np.diff(padded_flag.astype(np.int8))
            starts = np.where(transitions == 1)[0]
            ends = np.where(transitions == -1)[0]
            for s_idx, e_idx in zip(starts, ends):
                if (e_idx - s_idx) >= max(self.min_length, min_block_len // 2):
                    raw_blocks.append((int(s_idx), int(e_idx)))

        if not raw_blocks:
            raw_blocks.append((0, n))

        # 6b. 若某超长候选区间将“真实平顶平台”与“超缓减速斜坡”连成一片 (如 7.5 万点慢减速导致短窗 step_delta < 门限)，
        # 用 3x 宽跨距长窗差分对该块做二次切分，精准剥离平顶稳态核心并剔除慢减速尾巴！
        if n >= 2000 and len(raw_blocks) > 1:
            is_single_160g_tmp = (self.expected_step_counts == (1,))
            split_drift_lim = max(2.0, 0.08 * sig_range) if is_single_160g_tmp else max(0.95, 0.025 * sig_range)
            split_std_lim = max(8.0, 0.08 * sig_range) if is_single_160g_tmp else max(6.5, 0.04 * sig_range)
            refined_blocks: List[Tuple[int, int]] = []
            for s_idx, e_idx in raw_blocks:
                blk_len = e_idx - s_idx
                sub_arr = arr[s_idx:e_idx]
                q_t = max(1, blk_len // 6)
                blk_drift = abs(float(np.mean(sub_arr[:q_t])) - float(np.mean(sub_arr[-q_t:])))
                blk_std = float(np.std(sub_arr))
                if blk_len >= max(min_block_len * 2, 1000) and (blk_drift > split_drift_lim or blk_std > split_std_lim):
                    long_half = min(max(250, half_delta * 3), max(50, blk_len // 6))
                    long_delta = self._vectorized_step_delta(smoothed[s_idx:e_idx], long_half)
                    long_thresh = max(0.35, min(delta_thresh, 0.0035 * sig_range))
                    sub_steady = long_delta < long_thresh
                    sub_pad = np.concatenate(([False], sub_steady, [False]))
                    sub_tr = np.diff(sub_pad.astype(np.int8))
                    sub_starts = np.where(sub_tr == 1)[0]
                    sub_ends = np.where(sub_tr == -1)[0]
                    found_sub = False
                    for ss, ee in zip(sub_starts, sub_ends):
                        if (ee - ss) >= min_block_len:
                            refined_blocks.append((int(s_idx + ss), int(s_idx + ee)))
                            found_sub = True
                    if not found_sub:
                        refined_blocks.append((s_idx, e_idx))
                else:
                    refined_blocks.append((s_idx, e_idx))
            raw_blocks = refined_blocks

        # 7. 对每个候选稳态块裁剪首尾过渡沿，并进行平坦度 + Span <= 100 严格门禁校验
        candidate_plateaus = []
        is_single_160g_mode = (self.expected_step_counts == (1,))
        if n >= 2000:
            drift_limit = max(2.0, 0.08 * sig_range) if is_single_160g_mode else max(0.95, 0.025 * sig_range)
        else:
            drift_limit = max(3.5, 0.09 * sig_range) if is_single_160g_mode else max(2.5, 0.045 * sig_range)
        seg_std_limit = max(8.0, 0.08 * sig_range) if is_single_160g_mode else max(6.5, 0.04 * sig_range)

        def _is_monotonic_ramp_artifact(
            raw_s: int,
            raw_e: int,
            eff_s: int,
            eff_e: int,
            fq_m: float,
            lq_m: float,
            seg_drift: float,
            seg_len: int,
        ) -> bool:
            """
            判定候选区间是否属于离心机加/减速斜坡切片或缓慢减速尾部的量化台阶伪影:
            1. 仅针对单调过渡段 (before > first >= last > after 或 before < first <= last < after)，
               不会影响 0g 基线或 160g 峰值平台 (极值点两侧非单调)；
            2. 斜坡切片: 内部斜率与外侧斜率相当 (inner_slope / flank_slope >= 0.30)；
            3. 慢减速尾部 1-LSB 量化台阶伪影 (如 26->25->24 持续数百点):
               外侧斜率在整段宽度上的预期变化量 flank_slope * block_len <= 3.0 LSB，
               与真实保压平台 (即使 800 点短 80g 台阶也有 ~10 LSB 拐点突变) 存在数量级差距。
            """
            blk_len = max(1, raw_e - raw_s)
            pad_w = max(120, min(1500, blk_len))
            b_start = max(0, raw_s - pad_w)
            a_end = min(n, raw_e + pad_w)
            min_side_pts = max(120, blk_len // 2)

            # 近右边界慢减速量化残段剔除 (如减速到 36.9 LSB 时提前停止采集，末尾仅剩 0~200 点，不依赖极短右侧计算斜率):
            # 位于序列末端附近 (n - raw_e < min_side_pts)、占比小 (<6%) 且左侧单调缓慢逼近 (left_slope * blk_len <= 4.0 LSB)
            if (raw_s - b_start) >= min_side_pts and (a_end - raw_e) < min_side_pts:
                if blk_len < int(n * 0.06):
                    before_m = float(np.mean(arr[b_start:raw_s]))
                    left_slope = abs(fq_m - before_m) / max(1.0, (eff_s - raw_s) + (raw_s - b_start) * 0.5)
                    if abs(fq_m) > max(5.0, 0.12 * sig_range):
                        if (left_slope * blk_len) <= 4.0 or (
                            seg_drift >= 0.35
                            and left_slope > 1e-6
                            and (seg_drift / max(1.0, seg_len * (5.0 / 6.0))) / left_slope >= 0.30
                        ):
                            return True
                return False

            if (raw_s - b_start) < min_side_pts and (a_end - raw_e) >= min_side_pts:
                if blk_len < int(n * 0.06):
                    after_m = float(np.mean(arr[raw_e:a_end]))
                    right_slope = abs(after_m - lq_m) / max(1.0, (raw_e - eff_e) + (a_end - raw_e) * 0.5)
                    if abs(lq_m) > max(5.0, 0.12 * sig_range):
                        if (right_slope * blk_len) <= 4.0 or (
                            seg_drift >= 0.35
                            and right_slope > 1e-6
                            and (seg_drift / max(1.0, seg_len * (5.0 / 6.0))) / right_slope >= 0.30
                        ):
                            return True
                return False

            if raw_s <= b_start or a_end <= raw_e:
                return False

            before_m = float(np.mean(arr[b_start:raw_s]))
            after_m = float(np.mean(arr[raw_e:a_end]))
            mono_down = (before_m > fq_m + 0.15) and (fq_m >= lq_m - 0.15) and (lq_m > after_m + 0.15)
            mono_up = (before_m < fq_m - 0.15) and (fq_m <= lq_m + 0.15) and (lq_m < after_m - 0.15)
            if not (mono_down or mono_up):
                return False

            inner_span_pts = max(1.0, seg_len * (5.0 / 6.0))
            inner_slope = seg_drift / inner_span_pts
            left_slope = abs(fq_m - before_m) / max(1.0, (eff_s - raw_s) + (raw_s - b_start) * 0.5)
            right_slope = abs(after_m - lq_m) / max(1.0, (raw_e - eff_e) + (a_end - raw_e) * 0.5)
            flank_slope = 0.5 * (left_slope + right_slope)

            if flank_slope <= 1e-6:
                return True
            if seg_drift >= 0.35 and (inner_slope / flank_slope) >= 0.30:
                return True
            if (flank_slope * blk_len) <= 3.0:
                return True
            return False

        for s_idx, e_idx in raw_blocks:
            block_len = e_idx - s_idx
            trim = max(1, int(block_len * 0.10))
            eff_start = s_idx + trim
            eff_end = e_idx - trim
            if eff_end <= eff_start:
                eff_start, eff_end = s_idx, e_idx

            steady_points = arr[eff_start:eff_end]
            if self.steady_points_max > 0:
                steady_points = steady_points[: self.steady_points_max]

            if len(steady_points) < max(3, self.min_length // 2):
                continue

            # Span > 100 门禁: 平台内部峰峰值跨度超过 100 LSB 视为错误跳变 Fail，绝不能作为正确台阶！
            seg_span = float(np.max(steady_points) - np.min(steady_points))
            if self.max_jump_span and self.max_jump_span > 0 and seg_span > self.max_jump_span:
                result["is_fault"] = True
                result["fault_reasons"].append(
                    f"候选平台[{orig_indices[eff_start]}~{orig_indices[eff_end - 1]}]内部跨度Span={seg_span:.1f}>{self.max_jump_span:g}，已剔除并判Fail"
                )
                continue

            # 平坦度二次校验：剔除离心机缓慢降速斜坡 (比较首尾 1/6 区间均值漂移)
            q = max(1, len(steady_points) // 6)
            first_q_m = float(np.mean(steady_points[:q]))
            last_q_m = float(np.mean(steady_points[-q:]))
            drift = abs(first_q_m - last_q_m)
            seg_std = float(np.std(steady_points))
            if len(raw_blocks) > 1 and (drift > drift_limit or seg_std > seg_std_limit):
                continue

            # 连续斜坡切片与慢减速尾部 1-LSB 量化台阶伪影剔除 (不限制长度上限，彻底消除 7~8 万点减速段误检)
            if n >= 2000 and len(raw_blocks) > 1:
                if _is_monotonic_ramp_artifact(
                    s_idx, e_idx, eff_start, eff_end, first_q_m, last_q_m, drift, len(steady_points)
                ):
                    continue

            m = self._robust_trimmed_mean(steady_points)
            candidate_plateaus.append({
                "start": int(orig_indices[eff_start]),
                "end": int(orig_indices[eff_end - 1] + 1),
                "c_start": int(eff_start),
                "c_end": int(eff_end),
                "raw_start": int(s_idx),
                "raw_end": int(e_idx),
                "count": int(len(steady_points)),
                "mean": m,
                "std": seg_std,
                "span": seg_span,
                "abs_mean": abs(m),
            })

        # 8. 智能缝合同级被微弱抖动切碎的相邻平台 (修复 S1:-24.3 与 S2:-24.8 重复切分，并严禁沿减速斜坡链式合并)
        merged_plateaus = []
        merge_val_tol = max(3.0, min(12.0, 0.065 * sig_range))
        merge_gap_tol = max(15, int(n * 0.08))

        for p in candidate_plateaus:
            should_merge = False
            if merged_plateaus:
                prev = merged_plateaus[-1]
                val_diff = abs(p["mean"] - prev["mean"])
                gap_len = p["c_start"] - prev["c_end"]
                if val_diff <= merge_val_tol and gap_len <= merge_gap_tol:
                    # 校验两段中间的空隙没有离开当前台阶 (防止把隔着其他台阶或零位的两段误合并)
                    gap_ok = False
                    if gap_len <= 0:
                        gap_ok = True
                    else:
                        gap_vals = arr[prev["c_end"] : p["c_start"]]
                        gap_med = float(np.median(gap_vals))
                        gap_span = float(np.max(gap_vals) - np.min(gap_vals))
                        if abs(gap_med - prev["mean"]) <= max(5.0, merge_val_tol * 1.5) and (
                            not self.max_jump_span or gap_span <= self.max_jump_span
                        ):
                            gap_ok = True
                    if gap_ok:
                        # 合并后平坦度门禁: 严禁把缓慢减速斜坡上相邻的 1-LSB 量化段链式合并成 8000 点假斜坡平台！
                        cand_seg = arr[prev["c_start"] : p["c_end"]]
                        if self.steady_points_max > 0:
                            cand_seg = cand_seg[: self.steady_points_max]
                        q_m = max(1, len(cand_seg) // 6)
                        m_drift = abs(float(np.mean(cand_seg[:q_m])) - float(np.mean(cand_seg[-q_m:])))
                        m_std = float(np.std(cand_seg))
                        if m_drift <= drift_limit and m_std <= seg_std_limit:
                            should_merge = True

            if should_merge:
                prev = merged_plateaus[-1]
                new_c_start = prev["c_start"]
                new_c_end = p["c_end"]
                new_raw_start = prev.get("raw_start", new_c_start)
                new_raw_end = p.get("raw_end", new_c_end)
                seg = arr[new_c_start:new_c_end]
                if self.steady_points_max > 0:
                    seg = seg[: self.steady_points_max]
                new_m = self._robust_trimmed_mean(seg)
                merged_plateaus[-1] = {
                    "start": int(orig_indices[new_c_start]),
                    "end": int(orig_indices[new_c_end - 1] + 1),
                    "c_start": new_c_start,
                    "c_end": new_c_end,
                    "raw_start": new_raw_start,
                    "raw_end": new_raw_end,
                    "count": int(len(seg)),
                    "mean": new_m,
                    "std": float(np.std(seg)),
                    "span": float(np.max(seg) - np.min(seg)),
                    "abs_mean": abs(new_m),
                }
            else:
                merged_plateaus.append(p)

        # 8b. 合并后复检单调斜坡伪影，防止多段微小减速量化块缝合后漏网
        if n >= 2000 and len(merged_plateaus) > 1:
            filtered_merged = []
            for p in merged_plateaus:
                seg = arr[p["c_start"] : p["c_end"]]
                q_m = max(1, len(seg) // 6)
                fq_m = float(np.mean(seg[:q_m]))
                lq_m = float(np.mean(seg[-q_m:]))
                m_drift = abs(fq_m - lq_m)
                if _is_monotonic_ramp_artifact(
                    p.get("raw_start", p["c_start"]),
                    p.get("raw_end", p["c_end"]),
                    p["c_start"],
                    p["c_end"],
                    fq_m,
                    lq_m,
                    m_drift,
                    len(seg),
                ):
                    continue
                filtered_merged.append(p)
            if filtered_merged:
                merged_plateaus = filtered_merged

        # 8c. 峰值后滑行减速斜坡残留剔除:
        # 离心机实测台阶均在升速至峰值平台 (160g) 之前或峰值处产生；峰值之后同号缓慢滑行下降段上出现的短小量化块
        # (长度明显短于峰值且 < 6% 总长，且峰值到该段之间平滑单调衰减无回零重升) 一律视为减速伪影剔除。
        if n >= 2000 and len(merged_plateaus) > 1:
            peak_p = max(merged_plateaus, key=lambda x: x["abs_mean"])
            peak_abs = peak_p["abs_mean"]
            if peak_abs > max(10.0, 0.25 * sig_range):
                cleaned_post_peak = []
                for p in merged_plateaus:
                    is_post_peak_stub = False
                    if (
                        p is not peak_p
                        and p["c_start"] > peak_p["c_end"]
                        and (p["mean"] * peak_p["mean"] > 0)
                        and p["abs_mean"] >= max(5.0, 0.14 * peak_abs)
                        and p["abs_mean"] < peak_abs * 0.92
                        and p["count"] < max(int(n * 0.06), int(peak_p["count"] * 0.65))
                    ):
                        # 校验 peak_p -> p 之间是否平滑滑行减速 (未跌过 0g 再重新爬坡)
                        mid_seg = arr[peak_p["c_end"] : p["c_start"]]
                        if len(mid_seg) >= 100:
                            s_sign = 1.0 if peak_p["mean"] >= 0 else -1.0
                            signed_mid = mid_seg * s_sign
                            p_signed = p["mean"] * s_sign
                            peak_signed = peak_p["mean"] * s_sign
                            # 滑行段基本保持在 [p_signed - 4, peak_signed + 4] 之间且呈单调下降趋势
                            if (
                                float(np.percentile(signed_mid, 2)) >= p_signed - 4.0
                                and float(np.percentile(signed_mid, 98)) <= peak_signed + 4.0
                                and float(np.mean(signed_mid[: max(1, len(signed_mid) // 4)]))
                                > float(np.mean(signed_mid[-max(1, len(signed_mid) // 4) :])) + 2.0
                            ):
                                is_post_peak_stub = True
                    if not is_post_peak_stub:
                        cleaned_post_peak.append(p)
                if cleaned_post_peak:
                    merged_plateaus = cleaned_post_peak

        if not merged_plateaus:
            if self.expected_step_counts:
                exp_desc = "或".join(str(c) for c in self.expected_step_counts)
                result["is_fault"] = True
                result["fault_reasons"].append(
                    f"合理台阶数不符(实测0个，要求{exp_desc}个合理台阶)，数据异常 Fail"
                )
            return result

        # 9. 完备且无崩溃的 0g 基线与非零加速度台阶分区 (彻底修复 `is not in list` 边界崩溃)
        max_abs = max(p["abs_mean"] for p in merged_plateaus)
        zero_thresh = max(5.0, min(40.0, 0.14 * max_abs))

        p_0_raw = [p for p in merged_plateaus if p["abs_mean"] < zero_thresh]
        if p_0_raw:
            # 关键修复 (零位污染根因):
            # 离心机降速滑行末端往往未完全停转 (例如正向停在 +5~+10 LSB、负向停在 -5~-10 LSB，均小于 zero_thresh)，
            # 若把峰值后的降速残余段混入 0g 基线，会把正向 0g 拉正(如 +2.91)、负向 0g 拉负(如 -1.59)，
            # 导致双轴扣零位后跨度被双边压缩、标定 ratio 偏大、二次实测 160g 整体超限 (>325 LSB)！
            # 因此：当存在加速起转前的静止 0g 平台 (pre_spin_p0) 时，0g 零位必须严格只取起转前静止段，
            # 绝不混入峰值后的降速滑行段；同时裁去开头上电稳定过渡区，仅取起转前完全稳定的核心区稳健均值。
            first_nonzero_start = min(
                (p["c_start"] for p in merged_plateaus if p["abs_mean"] >= zero_thresh),
                default=n,
            )
            pre_spin_p0 = [p for p in p_0_raw if p["c_end"] <= first_nonzero_start]
            zero_source_plateaus = pre_spin_p0 if pre_spin_p0 else p_0_raw

            zero_segments: List[np.ndarray] = []
            for zp in zero_source_plateaus:
                z_seg = arr[zp["c_start"] : zp["c_end"]]
                if len(z_seg) >= 20 and zp["c_start"] <= max(50, int(n * 0.05)):
                    # 开头上电 0g 段额外裁去前段上电收敛区 (25% 或 discard_frames，上限为段长一半)
                    head_cut = min(len(z_seg) // 2, max(int(self.discard_frames), int(len(z_seg) * 0.25)))
                    z_core = z_seg[head_cut:]
                    if len(z_core) >= 8:
                        z_seg = z_core
                z_m = self._robust_zero_mode(z_seg)
                zp["mean"] = z_m
                zp["abs_mean"] = abs(z_m)
                zero_segments.append(z_seg)
            all_zero_pts = np.concatenate(zero_segments) if zero_segments else np.array([], dtype=np.float64)
            baseline_0 = self._robust_zero_mode(all_zero_pts)
            result["mean_0"] = float(baseline_0)
        else:
            baseline_0 = 0.0

        p_0 = []
        nonzero = []
        for p in merged_plateaus:
            if p["abs_mean"] < zero_thresh or abs(p["mean"] - baseline_0) < zero_thresh:
                p["stage"] = "0g"
                p["step_num"] = 0
                p_0.append(p)
            else:
                nonzero.append(p)

        # 若长时序中存在明显单极性主测试，检测是否共振重启后出现反向漂移台阶 (如 Image 5: +75 后掉到 -60)
        pos_nonzero = sorted([p for p in nonzero if p["mean"] >= 0], key=lambda x: x["abs_mean"])
        neg_nonzero = sorted([p for p in nonzero if p["mean"] < 0], key=lambda x: x["abs_mean"])

        max_pos = pos_nonzero[-1]["abs_mean"] if pos_nonzero else 0.0
        max_neg = neg_nonzero[-1]["abs_mean"] if neg_nonzero else 0.0

        # 直接在排序列表中分配 stage 与 step_num，绝不调用 .index(p)
        for idx, p in enumerate(pos_nonzero, start=1):
            p["step_num"] = idx
            ratio = p["abs_mean"] / max_pos if max_pos > 0 else 1.0
            if idx == len(pos_nonzero):
                p["stage"] = "160g"
            elif 0.35 <= ratio <= 0.65 and len(pos_nonzero) <= 3:
                p["stage"] = "80g"
            else:
                p["stage"] = f"Step{idx}"

        for idx, p in enumerate(neg_nonzero, start=1):
            p["step_num"] = idx
            ratio = p["abs_mean"] / max_neg if max_neg > 0 else 1.0
            if idx == len(neg_nonzero):
                p["stage"] = "160g"
            elif 0.35 <= ratio <= 0.65 and len(neg_nonzero) <= 3:
                p["stage"] = "80g"
            else:
                p["stage"] = f"Step{idx}"

        # 若同时检测出正/负两极且伴有大量错误码 (长时序单轴测试)，说明器件中途重启导致零偏漂移反号
        if n_total >= 2000 and pos_nonzero and neg_nonzero and err_count >= 10:
            result["is_fault"] = True
            result["fault_reasons"].append(
                f"单轴测试中伴随错误码出现正负双极漂移(+{max_pos:.1f} / -{max_neg:.1f} LSB)，疑似共振重启"
            )

        result["plateaus"] = merged_plateaus
        result["nonzero_plateaus"] = nonzero
        result["num_steps"] = len(nonzero)

        if pos_nonzero:
            result["step_means_pos"] = [float(p["mean"]) for p in pos_nonzero]
            result["mean_160_pos"] = float(pos_nonzero[-1]["mean"])
            half_candidates = [p for p in pos_nonzero[:-1] if 0.35 <= (p["abs_mean"] / max_pos) <= 0.65]
            if half_candidates:
                best_80 = min(half_candidates, key=lambda x: abs(x["abs_mean"] / max_pos - 0.5))
                result["mean_80_pos"] = float(best_80["mean"])

        if neg_nonzero:
            result["step_means_neg"] = [float(p["mean"]) for p in neg_nonzero]
            result["mean_160_neg"] = float(neg_nonzero[-1]["mean"])
            half_candidates = [p for p in neg_nonzero[:-1] if 0.35 <= (p["abs_mean"] / max_neg) <= 0.65]
            if half_candidates:
                best_80 = min(half_candidates, key=lambda x: abs(x["abs_mean"] / max_neg - 0.5))
                result["mean_80_neg"] = float(best_80["mean"])

        # 10. 合理台阶数与阶梯比例门禁 (修复问题13: 未满 4 个 [40/80/120/160g] 或 2 个 [80/160g] 合理台阶必须报错 Fail!)
        if self.expected_step_counts:
            exp_desc = "或".join(str(c) for c in self.expected_step_counts)
            # 统计主极性方向的合理台阶列表
            if pos_nonzero and neg_nonzero:
                # 单轴同时出现正负非零台阶本身属于极性异常
                result["is_fault"] = True
                msg_mix = f"单轴同时出现正负双极台阶(正{len(pos_nonzero)}个/负{len(neg_nonzero)}个)，数据异常 Fail"
                if msg_mix not in result["fault_reasons"]:
                    result["fault_reasons"].append(msg_mix)
                main_steps = pos_nonzero if len(pos_nonzero) >= len(neg_nonzero) else neg_nonzero
            else:
                main_steps = pos_nonzero if pos_nonzero else neg_nonzero

            step_cnt = len(main_steps)
            if step_cnt not in self.expected_step_counts:
                result["is_fault"] = True
                result["fault_reasons"].append(
                    f"合理台阶数不符(实测{step_cnt}个，要求{exp_desc}个合理台阶)，数据异常 Fail"
                )
            else:
                # 校验台阶幅值分布合理性 (例如 2 台阶应约呈 1:2 [80g/160g]，4 台阶应约呈 1:2:3:4 [40/80/120/160g])
                abs_means = [p["abs_mean"] for p in main_steps]
                peak_abs = abs_means[-1] if abs_means else 0.0
                if peak_abs < 15.0:
                    result["is_fault"] = True
                    result["fault_reasons"].append(f"峰值台阶幅值过小({peak_abs:.1f} LSB)，数据异常 Fail")
                elif step_cnt in (2, 4):
                    # 校验时序单调递增 (离心机正常加载台阶按时间依次递增，防止峰值后回落/降速伪台阶混过)
                    steps_by_time = sorted(main_steps, key=lambda x: x["start"])
                    non_monotonic = any(
                        steps_by_time[i]["abs_mean"] < steps_by_time[i - 1]["abs_mean"] * 0.90
                        for i in range(1, len(steps_by_time))
                    )
                    if non_monotonic:
                        result["is_fault"] = True
                        result["fault_reasons"].append(
                            "台阶时序非单调递增(出现峰值后回落或异常台阶)，数据异常 Fail"
                        )
                    unreasonable = False
                    for idx_k, val_abs in enumerate(abs_means, start=1):
                        expected_ratio = idx_k / float(step_cnt)
                        actual_ratio = val_abs / peak_abs
                        # 允许 ±0.22 的比例裕度 (兼顾零偏/非线性与低灵敏度量化)
                        if abs(actual_ratio - expected_ratio) > 0.22:
                            unreasonable = True
                            break
                    if unreasonable:
                        ratios_str = "/".join(f"{v/peak_abs:.2f}" for v in abs_means)
                        result["is_fault"] = True
                        result["fault_reasons"].append(
                            f"台阶幅值比例异常(实测归一化比例 {ratios_str}，不符合均匀 {step_cnt} 台阶分布)，数据异常 Fail"
                        )

        return result

    def detect_and_extract_segments(self, series: np.ndarray) -> Dict[str, List[np.ndarray]]:
        """
        核心边沿检测逻辑 (兼容保留老波形测试)
        检测正向台阶 (上升沿 -> 下降沿) 与 负向台阶 (下降沿 -> 上升沿)
        """
        if len(series) < self.window_size:
            return {"positive": [], "negative": []}

        smoothed = np.convolve(series, np.ones(self.window_size) / self.window_size, mode="valid")
        filtered_a = smoothed.copy()
        filtered_b = smoothed.copy()

        filtered_a[filtered_a < self.zero_division_p] = self.zero_division_p
        filtered_b[filtered_b > self.zero_division_n] = self.zero_division_n

        rise_edges_a = np.where((filtered_a[:-1] == self.zero_division_p) & (filtered_a[1:] > self.zero_division_p))[0] + 1
        fall_edges_a = np.where((filtered_a[:-1] > self.zero_division_p) & (filtered_a[1:] == self.zero_division_p))[0] + 1

        fall_edges_b = np.where((filtered_b[:-1] == self.zero_division_n) & (filtered_b[1:] < self.zero_division_n))[0] + 1
        rise_edges_b = np.where((filtered_b[:-1] < self.zero_division_n) & (filtered_b[1:] == self.zero_division_n))[0] + 1

        pos_segments = []
        i, j = 0, 0
        while i < len(rise_edges_a) and j < len(fall_edges_a):
            rise_idx = rise_edges_a[i]
            fall_idx = fall_edges_a[j]
            if rise_idx < fall_idx:
                segment = smoothed[rise_idx:fall_idx]
                if len(segment) >= self.min_length:
                    pos_segments.append(segment)
                i += 1
                j += 1
            else:
                j += 1

        neg_segments = []
        i, j = 0, 0
        while i < len(fall_edges_b) and j < len(rise_edges_b):
            fall_idx = fall_edges_b[i]
            rise_idx = rise_edges_b[j]
            if fall_idx < rise_idx:
                segment = smoothed[fall_idx:rise_idx]
                if len(segment) >= self.min_length:
                    neg_segments.append(segment)
                i += 1
                j += 1
            else:
                j += 1

        return {"positive": pos_segments, "negative": neg_segments}

    def crop_steady_state(self, raw_segment: np.ndarray) -> Optional[np.ndarray]:
        """
        裁剪过渡态并截取稳态数据:
        若 steady_points_max > 0，则限制在 steady_points_max 点 (兼容老单元测试)；
        若 steady_points_max == 0，则自适应保留过渡态过滤后的全部稳态数据 (需求 3)。
        """
        if len(raw_segment) <= self.discard_frames:
            return None

        cropped = raw_segment[self.discard_frames:]
        if len(cropped) < self.min_length:
            return None

        if self.steady_points_max > 0:
            steady_state = cropped[:self.steady_points_max]
        else:
            steady_state = cropped
        return steady_state

    def process_series_mean(self, series: np.ndarray) -> Tuple[Optional[float], Optional[float]]:
        """
        处理单通道完整序列，返回 (正向峰值稳态均值, 负向峰值稳态均值)
        结合自适应阶跃与传统边沿提取，保障 100% 鲁棒性。
        """
        plateau_res = self.detect_adaptive_plateaus(series)
        pos_val = plateau_res.get("mean_160_pos")
        neg_val = plateau_res.get("mean_160_neg")

        if pos_val is None and plateau_res.get("mean_80_pos") is not None:
            pos_val = plateau_res.get("mean_80_pos")
        if neg_val is None and plateau_res.get("mean_80_neg") is not None:
            neg_val = plateau_res.get("mean_80_neg")

        if pos_val is None or neg_val is None:
            arr = np.asarray(series, dtype=float)
            if self.valid_code_limit and self.valid_code_limit > 0:
                arr = arr[(arr >= -self.valid_code_limit) & (arr <= self.valid_code_limit)]
            segments = self.detect_and_extract_segments(arr)
            if pos_val is None:
                pos_means = []
                for seg in segments["positive"]:
                    steady = self.crop_steady_state(seg)
                    if steady is not None and len(steady) > 0:
                        if not self.max_jump_span or float(np.max(steady) - np.min(steady)) <= self.max_jump_span:
                            pos_means.append(float(np.mean(steady)))
                if pos_means:
                    pos_val = float(np.mean(pos_means))

            if neg_val is None:
                neg_means = []
                for seg in segments["negative"]:
                    steady = self.crop_steady_state(seg)
                    if steady is not None and len(steady) > 0:
                        if not self.max_jump_span or float(np.max(steady) - np.min(steady)) <= self.max_jump_span:
                            neg_means.append(float(np.mean(steady)))
                if neg_means:
                    neg_val = float(np.mean(neg_means))

        return pos_val, neg_val

    def process_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """批量处理包含多通道加速度列的 DataFrame"""
        results = []
        for col in df.columns:
            if df[col].dtype.kind not in "iuf":
                continue
            series = df[col].dropna().values
            pos_mean, neg_mean = self.process_series_mean(series)
            results.append({
                "Channel": col,
                "Pos_160g_Mean": pos_mean,
                "Neg_160g_Mean": neg_mean,
                "Status": "Valid" if (pos_mean is not None and neg_mean is not None) else "Missing_Edge"
            })
        return pd.DataFrame(results)

    def analyze_slot_plateaus(
        self,
        slot_series_map: Dict[int, List[float]],
        target_axis: str,
        fixture_map: Optional[Dict[int, str]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        对所有工位执行完整的鲁棒多台阶解析，返回每个工位的详细平台分析字典，
        包括 peak_mean、is_fault、fault_reasons 及全部台阶明细。
        """
        analysis_map: Dict[int, Dict[str, Any]] = {}
        for slot_idx, vals in slot_series_map.items():
            if not vals:
                analysis_map[slot_idx] = {
                    "peak_mean": None,
                    "plateau_res": self.detect_adaptive_plateaus(np.array([])),
                    "point_count": 0,
                    "is_fault": False,
                    "fault_reasons": [],
                }
                continue

            arr = np.asarray(vals, dtype=float)
            board_id = (slot_idx // 6) + 1
            default_fix = "N" if board_id in (1, 2) else "P"
            raw_fix = (fixture_map.get(slot_idx, default_fix) if fixture_map else default_fix).strip().upper()
            fixture = "N" if raw_fix in ("N", "A") else "P"

            plateau_res = self.detect_adaptive_plateaus(arr)
            pos_m = plateau_res.get("mean_160_pos")
            if pos_m is None:
                pos_m = plateau_res.get("mean_80_pos")
            neg_m = plateau_res.get("mean_160_neg")
            if neg_m is None:
                neg_m = plateau_res.get("mean_80_neg")

            peak_mean: Optional[float] = None
            if target_axis == "Axis1":
                if fixture == "P" and pos_m is not None:
                    peak_mean = pos_m
                elif fixture == "N" and neg_m is not None:
                    peak_mean = neg_m
                elif pos_m is not None or neg_m is not None:
                    peak_mean = pos_m if (neg_m is None or (pos_m is not None and abs(pos_m) >= abs(neg_m))) else neg_m
            elif target_axis == "Axis2":
                if fixture == "P" and neg_m is not None:
                    peak_mean = neg_m
                elif fixture == "N" and pos_m is not None:
                    peak_mean = pos_m
                elif pos_m is not None or neg_m is not None:
                    peak_mean = neg_m if (pos_m is None or (neg_m is not None and abs(neg_m) >= abs(pos_m))) else pos_m
            else:
                if pos_m is not None or neg_m is not None:
                    peak_mean = pos_m if (neg_m is None or (pos_m is not None and abs(pos_m) >= abs(neg_m))) else neg_m

            if peak_mean is None and not plateau_res.get("is_fault"):
                pos_old, neg_old = self.process_series_mean(arr)
                if target_axis == "Axis1":
                    peak_mean = pos_old if (fixture == "P" and pos_old is not None) else (
                        neg_old if (fixture == "N" and neg_old is not None) else (pos_old if pos_old is not None else neg_old)
                    )
                elif target_axis == "Axis2":
                    peak_mean = neg_old if (fixture == "P" and neg_old is not None) else (
                        pos_old if (fixture == "N" and pos_old is not None) else (neg_old if neg_old is not None else pos_old)
                    )
                else:
                    peak_mean = pos_old if pos_old is not None else neg_old

            if peak_mean is None and not plateau_res.get("is_fault"):
                clean = arr[(arr >= -self.valid_code_limit) & (arr <= self.valid_code_limit)] if self.valid_code_limit > 0 else arr
                if len(clean) > 0:
                    steady_part = clean[self.discard_frames:] if len(clean) > self.discard_frames else clean
                    peak_mean = float(np.mean(steady_part))

            analysis_map[slot_idx] = {
                "peak_mean": peak_mean,
                "plateau_res": plateau_res,
                "point_count": len(arr),
                "is_fault": bool(plateau_res.get("is_fault", False)),
                "fault_reasons": list(plateau_res.get("fault_reasons", [])),
            }

        return analysis_map

    def compute_slot_steady_means(
        self,
        slot_series_map: Dict[int, List[float]],
        target_axis: str,
        fixture_map: Optional[Dict[int, str]] = None
    ) -> Dict[int, Optional[float]]:
        """根据工位时序加速度序列，结合目标测试轴向与工装 P/N 属性，自适应计算各工位峰值稳态均值。"""
        analysis = self.analyze_slot_plateaus(slot_series_map, target_axis, fixture_map)
        return {s: info["peak_mean"] for s, info in analysis.items()}

    def _filter_valid_codes(self, arr: np.ndarray) -> np.ndarray:
        """剔除 |code| > valid_code_limit 的错误码"""
        if len(arr) == 0:
            return arr
        if self.valid_code_limit and self.valid_code_limit > 0:
            return arr[(arr >= -self.valid_code_limit) & (arr <= self.valid_code_limit)]
        return arr

    def merge_dual_axis_channel(
        self,
        series_axis1: Optional[List[float]],
        series_axis2: Optional[List[float]],
        p1_res: Optional[Dict[str, Any]] = None,
        p2_res: Optional[Dict[str, Any]] = None,
        custom_accel_seq: Optional[List[float]] = None,
        fixed_step_g: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        双轴 (Axis1 + Axis2) 波形与台阶合流引擎:
        1. 原始波形合流: 将 Axis1 与 Axis2 原始码值序列首尾拼接 (用于绘制完整双轴过程图)。
        2. 稳态阶梯合流: 提取 Axis1 与 Axis2 全部非零稳态平台有效数据段 (已剔除 >480 / <-480 错误码)，
           按码值均值从小到大排序后拼接。
        3. 性能指标与异常门禁: 汇总零偏、台阶均值、拟合灵敏度、非线性度，以及是否触发异常跳变/共振重启 Fail。
        """
        arr1 = np.asarray(series_axis1, dtype=float) if (series_axis1 is not None and len(series_axis1) > 0) else np.array([], dtype=float)
        arr2 = np.asarray(series_axis2, dtype=float) if (series_axis2 is not None and len(series_axis2) > 0) else np.array([], dtype=float)

        if p1_res is None:
            p1_res = self.detect_adaptive_plateaus(arr1)
        if p2_res is None:
            p2_res = self.detect_adaptive_plateaus(arr2)

        merged_raw = np.concatenate([arr1, arr2]) if (len(arr1) > 0 or len(arr2) > 0) else np.array([], dtype=float)

        # 收集双轴全部非零稳态平台切片 (剔除错误码 >480 / <-480)
        combined_segments = []
        for axis_label, arr, pres in [("Axis1", arr1, p1_res), ("Axis2", arr2, p2_res)]:
            if len(arr) == 0:
                continue
            for p in pres.get("nonzero_plateaus", []):
                s_i, e_i = int(p["start"]), int(p["end"])
                seg_vals = self._filter_valid_codes(arr[s_i:e_i])
                if len(seg_vals) > 0:
                    combined_segments.append({
                        "axis": axis_label,
                        "mean": float(p["mean"]),
                        "std": float(p["std"]),
                        "count": int(len(seg_vals)),
                        "stage": p.get("stage", ""),
                        "step_num": p.get("step_num", 0),
                        "values": seg_vals,
                    })

        combined_segments.sort(key=lambda x: x["mean"])

        merged_staircase = (
            np.concatenate([seg["values"] for seg in combined_segments])
            if combined_segments
            else np.array([], dtype=float)
        )
        merged_step_means = [seg["mean"] for seg in combined_segments]

        zero_vals = []
        if p1_res.get("mean_0") is not None:
            zero_vals.append(float(p1_res["mean_0"]))
        if p2_res.get("mean_0") is not None:
            zero_vals.append(float(p2_res["mean_0"]))
        zero_bias_lsb = float(np.mean(zero_vals)) if zero_vals else None

        is_fault = bool(p1_res.get("is_fault") or p2_res.get("is_fault"))
        fault_reasons = (
            [f"Axis1: {r}" for r in p1_res.get("fault_reasons", [])]
            + [f"Axis2: {r}" for r in p2_res.get("fault_reasons", [])]
        )

        fit_result = None
        num_merged_steps = len(merged_step_means)
        if num_merged_steps >= 2:
            accel_seq = None
            if custom_accel_seq and len(custom_accel_seq) == num_merged_steps:
                accel_seq = sorted([float(x) for x in custom_accel_seq])
            elif fixed_step_g and fixed_step_g > 0:
                neg_cnt = sum(1 for m in merged_step_means if m < 0)
                pos_cnt = sum(1 for m in merged_step_means if m > 0)
                if neg_cnt > 0 and pos_cnt > 0:
                    accel_seq = (
                        [-fixed_step_g * k for k in range(neg_cnt, 0, -1)]
                        + [fixed_step_g * k for k in range(1, pos_cnt + 1)]
                    )
                else:
                    sign = -1.0 if merged_step_means[0] < 0 else 1.0
                    accel_seq = sorted([sign * fixed_step_g * (k + 1) for k in range(num_merged_steps)])

            if accel_seq and len(accel_seq) == num_merged_steps:
                x_g = np.asarray(accel_seq, dtype=float)
                y_lsb = np.asarray(merged_step_means, dtype=float)
                slope, intercept = np.polyfit(x_g, y_lsb, 1)
                fitted = slope * x_g + intercept
                denom = float(np.max(y_lsb) - np.min(y_lsb))
                nonlin_pct = ((y_lsb - fitted) / denom * 100.0) if denom > 1e-6 else np.zeros_like(y_lsb)
                fit_result = {
                    "accel_g": x_g.tolist(),
                    "actual_lsb": y_lsb.tolist(),
                    "fitted_lsb": fitted.tolist(),
                    "nonlinearity_pct": nonlin_pct.tolist(),
                    "max_nonlinearity_pct": float(np.max(np.abs(nonlin_pct))),
                    "slope_lsb_per_g": float(slope),
                    "intercept_lsb": float(intercept),
                }

        return {
            "axis1_len": int(len(arr1)),
            "axis2_len": int(len(arr2)),
            "merged_raw": merged_raw,
            "merged_staircase": merged_staircase,
            "combined_segments": combined_segments,
            "merged_step_means": merged_step_means,
            "zero_bias_lsb": zero_bias_lsb,
            "p1_res": p1_res,
            "p2_res": p2_res,
            "fit_result": fit_result,
            "is_fault": is_fault,
            "fault_reasons": fault_reasons,
        }

    @staticmethod
    def _decimate_for_plot(arr: np.ndarray, max_points: int = 12000) -> Tuple[np.ndarray, np.ndarray]:
        """绘图降采样保真：横坐标保持真实点索引 (0 ~ N-1)"""
        n = len(arr)
        if n == 0:
            return np.array([]), np.array([])
        if n <= max_points:
            return np.arange(n), arr
        step = max(1, n // max_points)
        idx = np.arange(0, n, step)
        return idx, arr[idx]

    def create_staircase_plot(self, series: np.ndarray, title: str, output_path: str):
        """生成单序列过程图并保存至指定路径 (纵坐标=码值 LSB，横坐标=点的个数)"""
        arr = np.asarray(series, dtype=float)
        x_idx, y_vals = self._decimate_for_plot(arr)
        plt.figure(figsize=(10, 4.5))
        plt.plot(x_idx, y_vals, label="实测码值 (LSB)", color="#1f77b4", linewidth=1.0)
        plt.axhline(y=self.zero_division_p, color="r", linestyle="--", alpha=0.5, label=f"正阈值 (+{self.zero_division_p:g})")
        plt.axhline(y=self.zero_division_n, color="g", linestyle="--", alpha=0.5, label=f"负阈值 ({self.zero_division_n:g})")
        plt.title(title)
        plt.xlabel("点的个数 (Sample Points)")
        plt.ylabel("码值 (LSB)")
        plt.legend(loc="best", fontsize=9)
        plt.grid(True, linestyle=":", alpha=0.6)
        plt.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        plt.savefig(output_path, dpi=150)
        plt.close()

    def create_waveform_with_plateaus_plot(
        self,
        series: np.ndarray,
        plateau_res: Dict[str, Any],
        title: str,
        output_path: str,
        step_only_pass: bool = False,
        fail_tag: Optional[str] = None,
    ):
        """生成单轴原始波形与自适应台阶识别标注图 (自动过滤 |码值|>480 干扰显示，突出真实台阶与状态标识)"""
        arr = np.asarray(series, dtype=float)
        if len(arr) == 0:
            return

        # 绘图时分离有效码值与错误码，避免 508 / -500 压扁纵轴导致台阶看不清
        if self.valid_code_limit and self.valid_code_limit > 0:
            valid_mask = (arr >= -self.valid_code_limit) & (arr <= self.valid_code_limit)
            valid_x = np.where(valid_mask)[0]
            valid_y = arr[valid_mask]
            err_cnt = int(np.sum(~valid_mask))
        else:
            valid_x = np.arange(len(arr))
            valid_y = arr
            err_cnt = 0

        plt.figure(figsize=(11, 4.8))
        if len(valid_y) > 0:
            step = max(1, len(valid_y) // 12000)
            plt.plot(valid_x[::step], valid_y[::step], color="#1565C0", linewidth=0.9, label=f"有效码值 (已忽略错误码: {err_cnt}点)")
        else:
            x_idx, y_vals = self._decimate_for_plot(arr)
            plt.plot(x_idx, y_vals, color="#C62828", linewidth=0.9, label="全部为错误码 (|码值|>480)")

        for p in plateau_res.get("nonzero_plateaus", []):
            s_i, e_i, m_val = p["start"], p["end"], p["mean"]
            plt.axvspan(s_i, e_i, color="#FFB300", alpha=0.22)
            plt.hlines(m_val, s_i, e_i, colors="#D32F2F", linestyles="-", linewidth=1.8)
            mid_x = (s_i + e_i) / 2.0
            plt.annotate(
                f"S{p.get('step_num', '')}: {m_val:.1f}",
                xy=(mid_x, m_val),
                xytext=(0, 8 if m_val >= 0 else -14),
                textcoords="offset points",
                ha="center",
                fontsize=8,
                color="#B71C1C",
                fontweight="bold",
            )

        if fail_tag:
            title = f"{title} [FAIL: {fail_tag}]"
            title_color = "#C62828"
        elif step_only_pass:
            has_step = len(plateau_res.get("nonzero_plateaus", [])) >= 1
            if has_step:
                title = f"{title} [PASS]"
                title_color = "#2E7D32"
            else:
                title = f"{title} [FAIL: 无有效台阶]"
                title_color = "#C62828"
        else:
            if plateau_res.get("is_fault"):
                title = f"{title} [FAIL: 异常跳变/重启]"
                title_color = "#C62828"
            else:
                title = f"{title} [PASS]"
                title_color = "#2E7D32"

        plt.axhline(y=0, color="#607D8B", linestyle="--", linewidth=0.8, alpha=0.7)
        plt.title(title, color=title_color)
        plt.xlabel("点的个数 (Sample Points)")
        plt.ylabel("码值 (LSB)")
        plt.legend(loc="best", fontsize=9)
        plt.grid(True, linestyle=":", alpha=0.6)
        plt.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        plt.savefig(output_path, dpi=150)
        plt.close()

    def create_dual_axis_merged_waveform_plot(
        self,
        series_axis1: np.ndarray,
        series_axis2: np.ndarray,
        p1_res: Dict[str, Any],
        p2_res: Dict[str, Any],
        title: str,
        output_path: str,
    ):
        """
        生成双轴合并原始波形过程图 (纵坐标=码值 LSB，横坐标=点的个数)，
        绘图中自动过滤 |码值|>480 的错误码毛刺以清晰呈现真实双轴台阶。
        """
        arr1 = np.asarray(series_axis1, dtype=float) if (series_axis1 is not None and len(series_axis1) > 0) else np.array([], dtype=float)
        arr2 = np.asarray(series_axis2, dtype=float) if (series_axis2 is not None and len(series_axis2) > 0) else np.array([], dtype=float)
        if len(arr1) == 0 and len(arr2) == 0:
            return

        plt.figure(figsize=(12, 5.2))
        n1 = len(arr1)

        if n1 > 0:
            m1 = (arr1 >= -self.valid_code_limit) & (arr1 <= self.valid_code_limit) if self.valid_code_limit > 0 else np.ones(n1, dtype=bool)
            x1_v = np.where(m1)[0]
            y1_v = arr1[m1]
            if len(y1_v) > 0:
                st1 = max(1, len(y1_v) // 8000)
                plt.plot(x1_v[::st1], y1_v[::st1], color="#1565C0", linewidth=0.9, label=f"Axis1 ({n1} 点)")
            for p in (p1_res or {}).get("nonzero_plateaus", []):
                s_i, e_i, m_val = p["start"], p["end"], p["mean"]
                plt.axvspan(s_i, e_i, color="#42A5F5", alpha=0.18)
                plt.hlines(m_val, s_i, e_i, colors="#0D47A1", linewidth=1.8)
                plt.annotate(
                    f"{m_val:.1f}",
                    xy=((s_i + e_i) / 2.0, m_val),
                    xytext=(0, 6 if m_val >= 0 else -13),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8,
                    color="#0D47A1",
                )

        if len(arr2) > 0:
            m2 = (arr2 >= -self.valid_code_limit) & (arr2 <= self.valid_code_limit) if self.valid_code_limit > 0 else np.ones(len(arr2), dtype=bool)
            x2_v = np.where(m2)[0]
            y2_v = arr2[m2]
            if len(y2_v) > 0:
                st2 = max(1, len(y2_v) // 8000)
                plt.plot(x2_v[::st2] + n1, y2_v[::st2], color="#EF6C00", linewidth=0.9, label=f"Axis2 ({len(arr2)} 点)")
            for p in (p2_res or {}).get("nonzero_plateaus", []):
                s_i, e_i, m_val = p["start"] + n1, p["end"] + n1, p["mean"]
                plt.axvspan(s_i, e_i, color="#FFA726", alpha=0.18)
                plt.hlines(m_val, s_i, e_i, colors="#BF360C", linewidth=1.8)
                plt.annotate(
                    f"{m_val:.1f}",
                    xy=((s_i + e_i) / 2.0, m_val),
                    xytext=(0, 6 if m_val >= 0 else -13),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8,
                    color="#BF360C",
                )

        if n1 > 0 and len(arr2) > 0:
            plt.axvline(x=n1, color="#37474F", linestyle="--", linewidth=1.2, alpha=0.8, label="Axis1 / Axis2 合流分界")

        is_fault = bool((p1_res or {}).get("is_fault") or (p2_res or {}).get("is_fault"))
        if is_fault:
            title = f"{title} [FAIL: 异常跳变/重启]"

        plt.axhline(y=0, color="#78909C", linestyle=":", linewidth=0.9)
        plt.title(title, color="#C62828" if is_fault else "#000000")
        plt.xlabel("点的个数 (Sample Points)")
        plt.ylabel("码值 (LSB)")
        plt.legend(loc="best", fontsize=9)
        plt.grid(True, linestyle=":", alpha=0.6)
        plt.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        plt.savefig(output_path, dpi=150)
        plt.close()

    def create_dual_axis_staircase_plot(
        self,
        combined_segments: List[Dict[str, Any]],
        title: str,
        output_path: str,
    ):
        """生成双轴合并稳态阶梯图 (纵坐标=码值 LSB，横坐标=点的个数)"""
        if not combined_segments:
            return

        merged_vals = np.concatenate([seg["values"] for seg in combined_segments])
        x_idx, y_vals = self._decimate_for_plot(merged_vals, max_points=12000)

        plt.figure(figsize=(11, 5.0))
        plt.plot(x_idx, y_vals, color="#1976D2", linewidth=0.9, label="合并稳态码值 (LSB)")

        cur_x = 0
        for idx, seg in enumerate(combined_segments, start=1):
            cnt = seg["count"]
            m_val = seg["mean"]
            mid_x = cur_x + cnt / 2.0
            if cur_x > 0:
                plt.axvline(x=cur_x, color="#B0BEC5", linestyle="--", linewidth=0.7, alpha=0.8)
            plt.hlines(m_val, cur_x, cur_x + cnt, colors="#D32F2F", linewidth=1.5, alpha=0.85)
            plt.annotate(
                f"#{idx}\n{m_val:.1f}",
                xy=(mid_x, m_val),
                xytext=(0, 8 if m_val >= 0 else -20),
                textcoords="offset points",
                ha="center",
                fontsize=8,
                color="#B71C1C",
            )
            cur_x += cnt

        plt.axhline(y=0, color="#607D8B", linestyle=":", linewidth=0.9)
        plt.title(title)
        plt.xlabel("点的个数 (Sample Points)")
        plt.ylabel("码值 (LSB)")
        plt.legend(loc="upper left", fontsize=9)
        plt.grid(True, linestyle=":", alpha=0.6)
        plt.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        plt.savefig(output_path, dpi=150)
        plt.close()

    def create_nonlinearity_fitting_plot(
        self,
        fit_result: Dict[str, Any],
        title: str,
        output_path: str,
    ):
        """生成双轴合并台阶线性拟合与非线性度分析图"""
        if not fit_result:
            return
        x_g = fit_result["accel_g"]
        y_act = fit_result["actual_lsb"]
        y_fit = fit_result["fitted_lsb"]
        slope = fit_result["slope_lsb_per_g"]
        max_nl = fit_result["max_nonlinearity_pct"]

        plt.figure(figsize=(8.5, 5.2))
        plt.plot(x_g, y_act, "bo-", linewidth=1.4, markersize=6, label="实测台阶均值 (LSB)")
        plt.plot(x_g, y_fit, "r--", linewidth=1.4, label=f"线性拟合 (Slope={slope:.4f} LSB/g, MaxNL={max_nl:.3f}%)")
        plt.title(title)
        plt.xlabel("加速度输入 (g)")
        plt.ylabel("码值输出 (LSB)")
        plt.legend(loc="best", fontsize=9)
        plt.grid(True, linestyle=":", alpha=0.6)
        plt.tight_layout()
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        plt.savefig(output_path, dpi=150)
        plt.close()
