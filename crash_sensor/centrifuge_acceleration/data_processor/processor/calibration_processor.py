"""
CrashSensor 离心机标定计算引擎与 MTP 模板定位替换处理器
1. 1.5 倍量程折算与带符号补码基准
2. Span 合理性门禁校验 [S_min, S_max]，严防除零与极小值溢出
3. 核心标定公式: round(961 * 2^20 / (Span + 1))
4. before-calibration 模板定位替换 6 处地址
5. CFG22<13> 控制位置位 1 (TRIM 标定使能)
"""

import os
import re
import csv
import datetime
import configparser
from typing import Dict, List, Optional, Tuple, Any


class SpanGateError(ValueError):
    """跨度超出硬件合理性门禁异常"""
    pass


class CalibrationProcessor:
    """
    标定校准计算与 MTP 文件更新器
    """

    DEFAULT_SCALE_FACTOR = 1.5
    DEFAULT_CONST_NUMERATOR = 961 * (2 ** 20)  # 1007681536
    DEFAULT_SPAN_MIN = 600.0
    DEFAULT_SPAN_MAX = 3600.0

    # =========================================================================
    # 硬件底层码值映射规范 (修复问题15-第7项，严格按芯片设计规范注释入源码):
    # 1. 芯片未修调烧录默认状态下，传感器输出 10-bit 十进制范围 [-480, +480] (共 961 码)，
    #    对应芯片内部 data_trans 模块 16-bit 无符号十六进制范围 [0, 65535] (16'h0000 ~ 16'hFFFF，共 65536 码)。
    # 2. 开启快偏使能 FOC_EN (3D = F1，FOC/SOC 均开启) 时，传感器十进制输出 0 对齐内部 16-bit 中点 32767 (16'h7FFF)。
    # 3. 10-bit 十进制净码值 (已扣除各自轴向 0g 零位均值漂移并乘以 1.5 折算至 ±240g) 转为 16-bit 内部码值，
    #    并以 32767 (16'h7FFF) 为中心严格对称生成 min_foc / max_foc，防止正负向灵敏度不对称导致 0g 零位偏移:
    #       raw_span_16bit = ((pos_240g - neg_240g) / 961.0) * 65536.0
    #       a              = round(raw_span_16bit / 2.0)                  # 半跨度 (max - min) / 2
    #       min_foc        = 32767 - a                                    # 对应 -240g，写入 ADJ_DATA_TRANS_MIN (5B 5A)
    #       max_foc        = 32767 + a                                    # 对应 +240g，中点严格为 32767
    # 4. 32-bit 标度因数 ratio 公式:
    #       ratio = round((961 * 2^20) / (max_foc - min_foc + 1))
    #       - ADJ_DATA_TRANS_MAXH (地址 55 54): ratio 高 16 位 ((ratio >> 16) & 0xFFFF)
    #       - ADJ_DATA_TRANS_MAX  (地址 58 57): ratio 低 16 位 (ratio & 0xFFFF)
    # 5. 默认附加控制寄存器 (修改19-第1项 + 附件图3全套配置，全部大写):
    #    - 二次烧录默认配置 (关闭慢偏 SOC 测试，避免慢偏拉偏 160g 实测读数): 3D = D1 (bit5=0)
    #    - 三次烧录默认配置 (开启慢偏 SOC 出货):                             3D = F1 (bit5=1)
    #    - 通用附加寄存器: 64 03 / 63 E8 / 61 00 / 60 0A / 5E 07 / 5D DF / 4B 14 / 49 00 /
    #      40 24 / 3F 82 / 3A 24 / 39 0E / 37 00 / 36 00 / 33 10 / 69 -5 >=10
    # =========================================================================
    SENSOR_10BIT_CODE_SPAN = 961.0       # -480 ~ +480 共 961 个十进制码值
    INTERNAL_16BIT_FULL_SCALE = 65536.0  # 0 ~ 65535 共 65536 个内部 16-bit 码值
    INTERNAL_16BIT_ZERO_CODE = 32767.0   # 传感器十进制 0 对应内部 16'h7FFF (32767)
    COMMON_EXTRA_REGISTERS = {
        "64": "03",      # 自检上限阈值高
        "63": "E8",      # 自检上限阈值低
        "61": "00",      # 自检下限阈值高
        "60": "0A",      # 自检下限阈值低
        "5e": "07",      # 零位电容修调高
        "5d": "DF",      # 零位电容修调低
        "4b": "14",      # 时钟
        "49": "00",      # PGA
        "40": "24",      # 慢偏计数高
        "3f": "82",      # 慢偏计数低
        "3a": "24",      # 错误码高
        "39": "0E",      # 错误码低
        "37": "00",
        "36": "00",
        "33": "10",      # BITE自检B方案
        "69": "-5 >=10", # 相对减5且最低10
    }
    # 二次烧录默认配置: bit5=0 (3D=D1) 关闭慢偏，用于二次离心机 160g 测试验证
    BURN2_EXTRA_REGISTERS = {
        **COMMON_EXTRA_REGISTERS,
        "3d": "D1",
    }
    # 三次烧录默认配置: bit5=1 (3D=F1) 开启慢偏，用于最终出货烧录
    BURN3_EXTRA_REGISTERS = {
        **COMMON_EXTRA_REGISTERS,
        "3d": "F1",
    }
    # 标定导出默认对应二次烧录测试配置 (3D=D1 关闭慢偏)
    DEFAULT_EXTRA_REGISTERS = dict(BURN2_EXTRA_REGISTERS)
    # 针对特定寄存器做减法偏移时的默认最小十六进制下限 (如 69 减法后最低为 0x10，不能再小)
    DEFAULT_RELATIVE_MIN_HEX = {
        "69": 0x10,
    }

    # 标定 ADJ 寄存器地址标识
    TARGET_ADDRESSES = {
        "ADJ_MIN": "5B 5A",
        "ADJ_MAX": "58 57",
        "ADJ_MAXH": "55 54",
    }

    def __init__(
        self,
        config_path: Optional[str] = None,
        scale_factor: float = DEFAULT_SCALE_FACTOR,
        const_numerator: int = DEFAULT_CONST_NUMERATOR,
        span_min: float = DEFAULT_SPAN_MIN,
        span_max: float = DEFAULT_SPAN_MAX,
    ):
        self.scale_factor = scale_factor
        self.const_numerator = const_numerator
        self.span_min = span_min
        self.span_max = span_max

        if config_path and os.path.exists(config_path):
            self._load_config(config_path)

    def _load_config(self, config_path: str):
        cfg = configparser.ConfigParser()
        cfg.read(config_path, encoding="utf-8")
        if "Hardware" in cfg:
            self.scale_factor = cfg.getfloat("Hardware", "scale_factor", fallback=self.scale_factor)
        if "Calibration" in cfg:
            self.const_numerator = cfg.getint("Calibration", "const_numerator", fallback=self.const_numerator)
            self.span_min = cfg.getfloat("Calibration", "span_min", fallback=self.span_min)
            self.span_max = cfg.getfloat("Calibration", "span_max", fallback=self.span_max)

    def calculate_adj(
        self,
        pos_160g_mean: float,
        neg_160g_mean: float,
        pos_zero_mean: float = 0.0,
        neg_zero_mean: float = 0.0,
    ) -> Tuple[int, str, float]:
        """
        计算标定跨度与兼容 ADJ 值 (同步扣除正负轴各自的 0g 零位均值漂移误差):
        1. 扣除各自 0g 零位漂移: net_pos = pos_160g - pos_zero, net_neg = neg_160g - neg_zero
        2. 放大至 ±240g 等效值: pos_240g = net_pos * 1.5, neg_240g = net_neg * 1.5
        3. 跨度 Span = pos_240g - neg_240g
        4. 硬件合理性门禁校验: Span in [span_min, span_max]
        5. 返回: (adj_dec, adj_hex, span)
        """
        net_pos_160g = float(pos_160g_mean) - float(pos_zero_mean or 0.0)
        net_neg_160g = float(neg_160g_mean) - float(neg_zero_mean or 0.0)

        # 1. 放大 1.5 倍折算
        pos_240g = net_pos_160g * self.scale_factor
        neg_240g = net_neg_160g * self.scale_factor

        # 2. 跨度 Span
        span = pos_240g - neg_240g

        # 3. 硬件门禁防除零/溢出
        if span < self.span_min or span > self.span_max:
            raise SpanGateError(
                f"Span 门禁触发: 实际跨度 {span:.2f} 不在合理区间 [{self.span_min}, {self.span_max}] 内"
            )

        # 4. 标定公式计算
        diff = span + 1.0
        adj_dec = int(round(self.const_numerator / diff))

        # 限制在 16-bit 寄存器范围 (0 ~ 65535)
        adj_dec_clamped = max(0, min(65535, adj_dec))
        adj_hex = f"{adj_dec_clamped:04X}"

        return adj_dec_clamped, adj_hex, span

    def calculate_calibration_registers(
        self,
        pos_160g_mean: float,
        neg_160g_mean: float,
        pos_zero_mean: float = 0.0,
        neg_zero_mean: float = 0.0,
    ) -> Dict[str, Any]:
        """
        严格依据芯片硬件设计规范计算 3 个 16-bit 标定寄存器 (5B/5A, 58/57, 55/54) 及默认控制寄存器 (3D=F1):
        - 修复问题15-第3项: 先分别扣除正向轴与负向轴各自的 0g 零位均值 (如 -1.x LSB)，消除零偏漂移误差；
        - 修复问题15-第7项 + 对称归零升级: 传感器未修调默认状态下，十六进制 0~65535 对应十进制 -480~+480 (共 961 码)，
          且开启快偏 FOC_EN 时十进制 0 对齐内部 16-bit 码值 32767 (16'h7FFF)。为避免正负向数值不对称导致 0g 零位偏移，
          先求总跨度的半跨度 a = (max_raw - min_raw) / 2，再以 32767 为中心对称生成 min_foc 与 max_foc:
            1) net_pos_160g = pos_160g_mean - pos_zero_mean
               net_neg_160g = neg_160g_mean - neg_zero_mean
            2) pos_240g = net_pos_160g * 1.5, neg_240g = net_neg_160g * 1.5
            3) 10-bit 转为 16-bit 内部 FOC 对称码值 (严格中点 = 32767):
               raw_span_16 = (pos_240g - neg_240g) / 961 * 65536
               a           = round(raw_span_16 / 2)
               min_foc     = 32767 - a
               max_foc     = 32767 + a
            4) ADJ_DATA_TRANS_MIN  (地址 5B 5A) = min_foc (16-bit 无符号十六进制，全部大写)
            5) ratio (32-bit) = round((961 * 2^20) / (max_foc - min_foc + 1))
               ADJ_DATA_TRANS_MAXH (地址 55 54) = (ratio >> 16) & 0xFFFF (高 16 位)
               ADJ_DATA_TRANS_MAX  (地址 58 57) = ratio & 0xFFFF          (低 16 位)
            6) 默认附加控制寄存器: 3D=F1, 3A=24, 39=0E, 37=00, 36=00, 69=-5 >=10，全部十六进制保持大写。
        """
        pos_z = float(pos_zero_mean or 0.0)
        neg_z = float(neg_zero_mean or 0.0)

        # 1. 扣除各轴各自 0g 零位漂移误差
        net_pos_160g = float(pos_160g_mean) - pos_z
        net_neg_160g = float(neg_160g_mean) - neg_z

        # 2. 1.5 倍量程折算 (±160g -> ±240g)
        pos_240g = net_pos_160g * self.scale_factor
        neg_240g = net_neg_160g * self.scale_factor
        span = pos_240g - neg_240g

        if span < self.span_min or span > self.span_max:
            raise SpanGateError(
                f"Span 门禁触发: 扣零偏折算后实际跨度 {span:.2f} 不在合理区间 [{self.span_min}, {self.span_max}] 内"
            )

        # 3. 10-bit [-480, +480] (961 码) -> 16-bit 内部无符号 [0, 65535] (十进制 0 对应内部 32767 = 16'h7FFF)
        #    采用对称归零算法: 半跨度 a = (raw_max - raw_min) / 2，围绕 32767 加减 a，确保零位严格归零
        raw_span_16 = (span / self.SENSOR_10BIT_CODE_SPAN) * self.INTERNAL_16BIT_FULL_SCALE
        half_span_foc = raw_span_16 / 2.0
        half_span_int = int(round(half_span_foc))
        if half_span_int <= 0:
            raise SpanGateError(f"16-bit 映射半跨度非法: half_span_foc({half_span_foc:.2f}) <= 0")
        half_span_int = min(int(self.INTERNAL_16BIT_ZERO_CODE), half_span_int)

        center_code = int(self.INTERNAL_16BIT_ZERO_CODE)  # 32767 (16'h7FFF)
        min_foc = center_code - half_span_int
        max_foc = center_code + half_span_int
        span_foc = max_foc - min_foc
        if span_foc <= 0:
            raise SpanGateError(f"16-bit 映射跨度非法: max_foc({max_foc}) <= min_foc({min_foc})")

        # 4. ADJ_DATA_TRANS_MIN (地址 5B 5A): 对应 min_foc 的 16-bit 无符号十六进制
        min_u16 = min_foc & 0xFFFF

        # 5. {ADJ_DATA_TRANS_MAXH, ADJ_DATA_TRANS_MAX}: 32-bit ratio = round(961 * 2^20 / (max_foc - min_foc + 1))
        adj_32 = int(round(self.const_numerator / (float(span_foc) + 1.0)))
        adj_32 = max(0, min(0xFFFFFFFF, adj_32))
        maxh_u16 = (adj_32 >> 16) & 0xFFFF
        max_u16 = adj_32 & 0xFFFF

        # 合流标定仅输出 6 字节标度因数寄存器 (5B/5A/58/57/55/54，全部大写)；
        # 其余控制/附加寄存器 (64..69、二次 3D=D1 / 三次 3D=F1) 统一在“批量修改寄存器TXT”功能中配置，避免污染原始标定文件
        register_bytes = {
            "5b": f"{(min_u16 >> 8) & 0xFF:02X}",
            "5a": f"{min_u16 & 0xFF:02X}",
            "58": f"{(max_u16 >> 8) & 0xFF:02X}",
            "57": f"{max_u16 & 0xFF:02X}",
            "55": f"{(maxh_u16 >> 8) & 0xFF:02X}",
            "54": f"{maxh_u16 & 0xFF:02X}",
        }

        return {
            "pos_zero_mean": pos_z,
            "neg_zero_mean": neg_z,
            "net_pos_160g": net_pos_160g,
            "net_neg_160g": net_neg_160g,
            "pos_240g": pos_240g,
            "neg_240g": neg_240g,
            "span": span,
            "half_span_foc_16bit": half_span_int,
            "min_foc_16bit": min_foc,
            "max_foc_16bit": max_foc,
            "span_foc_16bit": span_foc,
            "adj_min_u16": min_u16,
            "adj_min_hex": f"{min_u16:04X}",
            "adj_32": adj_32,
            "adj_32_hex": f"{adj_32:08X}",
            "adj_maxh_u16": maxh_u16,
            "adj_maxh_hex": f"{maxh_u16:04X}",
            "adj_max_u16": max_u16,
            "adj_max_hex": f"{max_u16:04X}",
            "register_bytes": register_bytes,
        }

    @staticmethod
    def _parse_relative_rule(val_str: str) -> Optional[Tuple[int, Optional[int]]]:
        """
        解析相对偏移规则 (如 '-5', '-5 >=10', '-5 min=10', '+3', '-0x05 >=10')；
        返回 (delta, min_hex_val_or_None)；若不是相对偏移规则则返回 None。
        """
        s = str(val_str or "").strip()
        m = re.fullmatch(
            r"([+-])(?:0[xX]([0-9a-fA-F]+)|(\d+))(?:\s*(?:>=|min=)\s*([0-9a-fA-F]{1,2}))?",
            s,
            flags=re.IGNORECASE,
        )
        if not m:
            return None
        sign = -1 if m.group(1) == "-" else 1
        if m.group(2) is not None:
            delta = sign * int(m.group(2), 16)
        else:
            delta = sign * int(m.group(3), 10)
        min_bound = int(m.group(4), 16) if m.group(4) is not None else None
        return delta, min_bound

    @classmethod
    def normalize_register_rule_value(cls, val_str: Any) -> Optional[str]:
        """
        标准化寄存器修改值:
        - 相对偏移 (如 '-5', '-5 >=10', '-5 min=10', '+3', '-0x05') -> 规范保留符号、偏移量及可选下限 (如 '-5 >=10')
        - 绝对十六进制字节 (如 'f1', 'e', '24') -> 2 位大写十六进制 (如 'F1', '0E', '24')
        - 非法格式返回 None
        """
        s = str(val_str or "").strip()
        if not s:
            return None
        m = re.fullmatch(
            r"([+-])(?:0[xX]([0-9a-fA-F]+)|(\d+))(?:\s*(?:>=|min=)\s*([0-9a-fA-F]{1,2}))?",
            s,
            flags=re.IGNORECASE,
        )
        if m:
            sign_ch = m.group(1)
            mag_str = f"0x{m.group(2).upper()}" if m.group(2) is not None else str(int(m.group(3), 10))
            if m.group(4) is not None:
                return f"{sign_ch}{mag_str} >={m.group(4).upper().zfill(2)}"
            return f"{sign_ch}{mag_str}"
        if re.fullmatch(r"[0-9a-fA-F]{1,2}", s):
            return s.upper().zfill(2)
        return None

    @classmethod
    def get_preset_extra_registers(cls, preset: str = "burn2") -> Dict[str, str]:
        """
        获取二次烧录 / 三次烧录默认附加寄存器配置 (修改19-第1项):
        - 'burn2': 二次烧录测试默认 (关闭慢偏 SOC: 3D=D1)
        - 'burn3': 三次烧录出货默认 (开启慢偏 SOC: 3D=F1)
        """
        key = str(preset or "burn2").strip().lower()
        if key in ("burn3", "3", "ship", "soc_on", "f1"):
            return dict(cls.BURN3_EXTRA_REGISTERS)
        return dict(cls.BURN2_EXTRA_REGISTERS)

    @classmethod
    def format_preset_extra_text(cls, preset: str = "burn2") -> str:
        """将二次烧录或三次烧录默认附加寄存器预设格式化为逐行 TXT 文本"""
        return cls.format_register_config_text(cls.get_preset_extra_registers(preset))

    @classmethod
    def format_register_config_text(cls, register_bytes: Dict[str, str]) -> str:
        """
        将标定寄存器字节字典格式化为产线标准逐行 TXT 文本 (全部保持大写 HEX，支持相对偏移如 69 -5 >=10)
        """
        preferred_order = [
            "5B", "5A", "58", "57", "55", "54",
            "64", "63", "61", "60",
            "5E", "5D",
            "4B", "49",
            "40", "3F",
            "3D", "3A", "39", "37", "36", "33", "69",
        ]
        norm: Dict[str, str] = {}
        for k, v in register_bytes.items():
            nv = cls.normalize_register_rule_value(v)
            if nv is not None:
                norm[str(k).strip().upper()] = nv
        lines = []
        for addr in preferred_order:
            if addr in norm:
                lines.append(f"{addr} {norm[addr]}")
        for addr, val in norm.items():
            if addr not in preferred_order:
                lines.append(f"{addr} {val}")
        return "\n".join(lines) + ("\n" if lines else "")

    @classmethod
    def parse_register_config_text(cls, text: str) -> Dict[str, str]:
        """
        解析形如 `5B 59` / `3D F1` / `39 E` / `69 -5` / `69 -5 >=10` 的逐行寄存器配置文本，返回 {addr_lower: rule_str}。
        - 绝对值: 支持 1~2 位十六进制值自动补零并转为大写 (如 `39 e` -> `{"39": "0E"}`)；
        - 相对偏移: 支持 +/- 偏移及可选下限 `>=XX` / `min=XX` (如 `69 -5 >=10` -> `{"69": "-5 >=10"}`)；
        - 忽略空行及注释行 (# 或 // 开头)。
        """
        reg_map: Dict[str, str] = {}
        line_re = re.compile(
            r"^\s*([0-9a-fA-F]{2})\s+((?:[+-](?:0[xX][0-9a-fA-F]+|\d+)(?:\s*(?:>=|min=)\s*[0-9a-fA-F]{1,2})?)|[0-9a-fA-F]{1,2})(?:\s*(?:#|//).*)?\s*$",
            flags=re.IGNORECASE,
        )
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                continue
            m = line_re.match(raw_line)
            if m:
                nv = cls.normalize_register_rule_value(m.group(2))
                if nv is not None:
                    reg_map[m.group(1).lower()] = nv
        return reg_map

    @classmethod
    def parse_register_config_file(cls, file_path: str) -> Dict[str, str]:
        """从逐行寄存器配置 TXT 文件读取寄存器映射字典"""
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return cls.parse_register_config_text(f.read())

    @classmethod
    def patch_register_txt_content(
        cls,
        original_text: str,
        register_updates: Dict[str, str],
    ) -> Tuple[str, int, List[str]]:
        """
        精准原地替换逐行寄存器 TXT 文本:
        - 绝对值规则 (如 `5B 59`, `3D F1`): 直接替换为指定 2 位大写十六进制值；
        - 相对偏移规则 (如 `69 -5 >=10`, `69 -5`, `69 +3`): 在原 16 进制字节值基础上加减偏移量
          (如 0x17 - 5 = 0x12；寄存器 69 减法最低钳位 10 即 0x10，不能再小)，输出 2 位大写十六进制；
        - 绝对不修改任何其他寄存器行、注释、空行、原有缩进/空格及换行符 (\r\n / \n)！
        返回: (替换后文本, 实际替换次数, 变更记录列表)
        """
        norm_updates: Dict[str, str] = {}
        for k, v in register_updates.items():
            k_str = str(k).strip()
            if not re.fullmatch(r"[0-9a-fA-F]{2}", k_str):
                continue
            nv = cls.normalize_register_rule_value(v)
            if nv is not None:
                norm_updates[k_str.lower()] = nv

        if not norm_updates:
            return original_text, 0, []

        # 精确捕获: 前导空白 + 2位Hex地址 + 分隔空白 + 2位Hex数值 + 剩余行尾(含注释/空白) + 原始换行符
        line_re = re.compile(r"^([ \t]*)([0-9a-fA-F]{2})([ \t]+)([0-9a-fA-F]{2})([^\r\n]*)(\r?\n?)$")
        out_chunks: List[str] = []
        replace_count = 0
        changes: List[str] = []

        for line in original_text.splitlines(keepends=True):
            m = line_re.match(line)
            if m:
                lead_ws, addr_tok, sep_ws, old_val, tail, eol = m.groups()
                addr_key = addr_tok.lower()
                if addr_key in norm_updates:
                    rule_val = norm_updates[addr_key]
                    rel_parsed = cls._parse_relative_rule(rule_val)
                    if rel_parsed is not None:
                        delta, explicit_min = rel_parsed
                        old_int = int(old_val, 16)
                        if explicit_min is not None:
                            lower_bound = explicit_min
                        elif delta < 0 and addr_key in cls.DEFAULT_RELATIVE_MIN_HEX:
                            lower_bound = cls.DEFAULT_RELATIVE_MIN_HEX[addr_key]
                        else:
                            lower_bound = 0
                        new_int = max(lower_bound, min(255, old_int + delta))
                        new_val_fmt = f"{new_int:02X}"
                        change_desc = f"{addr_tok} {old_val} -> {addr_tok} {new_val_fmt} ({rule_val})"
                    else:
                        # 修复问题15: 替换写入的十六进制寄存器值全部保持大写 (如 3D F1, 58 C8)
                        new_val_fmt = rule_val.upper()
                        change_desc = f"{addr_tok} {old_val} -> {addr_tok} {new_val_fmt}"
                    new_line = f"{lead_ws}{addr_tok}{sep_ws}{new_val_fmt}{tail}{eol}"
                    out_chunks.append(new_line)
                    replace_count += 1
                    changes.append(change_desc)
                    continue
            out_chunks.append(line)

        return "".join(out_chunks), replace_count, changes

    @classmethod
    def patch_register_txt_file(
        cls,
        input_path: str,
        register_updates: Dict[str, str],
        output_path: Optional[str] = None,
    ) -> Tuple[str, int, List[str]]:
        """
        对单个寄存器 TXT 文件执行精准替换并写盘 (保留原始换行符与未修改行字节级一致)。
        若 output_path 为 None，则原地更新 input_path。
        """
        if not os.path.exists(input_path):
            raise FileNotFoundError(f"寄存器 TXT 文件不存在: {input_path}")

        with open(input_path, "r", encoding="utf-8", errors="ignore", newline="") as f:
            original_text = f.read()

        updated_text, count, changes = cls.patch_register_txt_content(original_text, register_updates)
        target = output_path or input_path
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(updated_text)

        return os.path.abspath(target), count, changes

    @classmethod
    def index_per_chip_config_dir(cls, per_chip_config_dir: str) -> Dict[str, Dict[str, str]]:
        """
        扫描并索引芯片标定寄存器配置目录，完整兼容：
        1. 直接选择单个 Calibration_Registers 文件夹；
        2. 选择上层多 LOT 目录 (如 Normal_Lot 或 2026/12/01)，自动递归检测全部
           LOT*/Calibration_Registers 文件夹内的单芯片标定 TXT；
        3. 若上述位置均无文件，兜底扫描子目录内有效寄存器配置 TXT (自动跳过 after-calibration 输出目录)。
        当同一颗芯片在多个 LOT 复测时，按文件修改时间升序覆盖，确保最新 LOT 的标定值生效。
        """
        chip_configs: Dict[str, Dict[str, str]] = {}
        if not per_chip_config_dir or not os.path.isdir(per_chip_config_dir):
            return chip_configs

        direct_txts: List[str] = []
        cal_reg_txts: List[str] = []
        fallback_txts: List[str] = []
        root_abs = os.path.abspath(per_chip_config_dir)

        for dp, dirnames, fns in os.walk(root_abs):
            # 跳过输出目录，避免误把已修改的 after-calibration 当作标定源配置
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in (
                    "after-calibration",
                    "after_calibration",
                    "symmetric-recalc",
                    "extracted-calibration",
                    "__pycache__",
                )
            ]
            rel_parts = [p.lower() for p in os.path.relpath(dp, root_abs).split(os.sep)] if dp != root_abs else []
            in_cal_reg_dir = ("calibration_registers" in rel_parts) or (os.path.basename(dp).lower() == "calibration_registers")
            is_root = (dp == root_abs)

            for fn in fns:
                if not fn.lower().endswith(".txt"):
                    continue
                full_p = os.path.join(dp, fn)
                if is_root:
                    direct_txts.append(full_p)
                elif in_cal_reg_dir:
                    cal_reg_txts.append(full_p)
                else:
                    fallback_txts.append(full_p)

        # 优先使用根目录直接 TXT + 全部 Calibration_Registers 子目录 TXT；若全空再兜底扫描其他子目录
        candidate_files = direct_txts + cal_reg_txts
        if not candidate_files:
            candidate_files = fallback_txts

        # 按修改时间升序排序：同芯片多 LOT 复测时，较新的 LOT 自动覆盖旧 LOT
        def _sort_key(p: str):
            try:
                return (os.path.getmtime(p), p)
            except Exception:
                return (0.0, p)

        for full_p in sorted(candidate_files, key=_sort_key):
            fn = os.path.basename(full_p)
            stem = os.path.splitext(fn)[0]
            chip_key = re.sub(
                r"(_cal_registers|-calibration-data|_calibration_data|-after-calibration|_after_calibration|-cal)$",
                "",
                stem,
                flags=re.IGNORECASE,
            )
            parsed = cls.parse_register_config_file(full_p)
            if parsed:
                chip_configs[chip_key.upper()] = parsed
                chip_configs[stem.upper()] = parsed
                stripped_key = chip_key.upper().lstrip("0")
                if stripped_key:
                    chip_configs[stripped_key] = parsed
                    if re.match(r"^[0-9A-F]{1,12}$", stripped_key):
                        chip_configs[stripped_key.zfill(12)] = parsed
                        if len(stripped_key) <= 11:
                            chip_configs[stripped_key.zfill(11)] = parsed

        return chip_configs

    @classmethod
    def extract_latest_calibration_txts(
        cls,
        source_dir: str,
        target_dir: str,
    ) -> Dict[str, Any]:
        """
        修改18-第3项: 从指定目录 (如跨多天/多LOT的 Centrifuge1/Data_Consolidation 目录) 一键扫描并提取
        每颗芯片最新的一份标定寄存器 TXT 到单个便携迁移文件夹:
        - 优先扫描根目录直接 TXT 与全部 Calibration_Registers 子目录 (自动跳过 after-calibration / symmetric-recalc / 目标目录自身)
        - 按芯片编号去重 (标准化为 12 位大写 HEX)，同一芯片在多天/多 LOT 复测时自动保留最新修改时间/最新日期路径的那份
        - 统一输出为 `{芯片编号}-calibration-data.txt`，可直接整目录拷贝迁移或用于“批量修改寄存器TXT”
        """
        if not source_dir or not os.path.isdir(source_dir):
            raise FileNotFoundError(f"源标定目录不存在: {source_dir}")

        src_abs = os.path.abspath(source_dir)
        dst_abs = os.path.abspath(target_dir)
        os.makedirs(dst_abs, exist_ok=True)
        dst_norm = os.path.normcase(dst_abs)

        direct_txts: List[str] = []
        cal_reg_txts: List[str] = []
        fallback_txts: List[str] = []

        for dp, dirnames, fns in os.walk(src_abs):
            dp_norm = os.path.normcase(os.path.abspath(dp))
            if dp_norm == dst_norm:
                dirnames[:] = []
                continue
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in (
                    "after-calibration",
                    "after_calibration",
                    "symmetric-recalc",
                    "extracted-calibration",
                    "__pycache__",
                )
                and os.path.normcase(os.path.abspath(os.path.join(dp, d))) != dst_norm
            ]
            rel_parts = [p.lower() for p in os.path.relpath(dp, src_abs).split(os.sep)] if dp != src_abs else []
            in_cal_reg_dir = ("calibration_registers" in rel_parts) or (os.path.basename(dp).lower() == "calibration_registers")
            is_root = (dp == src_abs)

            for fn in fns:
                if not fn.lower().endswith(".txt"):
                    continue
                full_p = os.path.join(dp, fn)
                if is_root:
                    direct_txts.append(full_p)
                elif in_cal_reg_dir:
                    cal_reg_txts.append(full_p)
                else:
                    fallback_txts.append(full_p)

        candidate_files = direct_txts + cal_reg_txts
        if not candidate_files:
            candidate_files = fallback_txts

        def _sort_key(p: str):
            try:
                return (os.path.getmtime(p), p)
            except Exception:
                return (0.0, p)

        latest_by_chip: Dict[str, Tuple[str, str]] = {}  # chip_id -> (src_path, raw_content)
        scanned_valid = 0
        duplicate_overwritten = 0

        for full_p in sorted(candidate_files, key=_sort_key):
            try:
                with open(full_p, "r", encoding="utf-8", errors="ignore", newline="") as f:
                    content = f.read()
            except Exception:
                continue
            parsed = cls.parse_register_config_text(content)
            # 确认至少包含标定寄存器 5b/5a/58/57/55/54 中一项，避免误拷无关说明 TXT
            if not any(k in parsed for k in ("5b", "5a", "58", "57", "55", "54")):
                continue

            scanned_valid += 1
            stem = os.path.splitext(os.path.basename(full_p))[0]
            chip_key = re.sub(
                r"(_cal_registers|-calibration-data|_calibration_data|-after-calibration|_after_calibration|-cal)$",
                "",
                stem,
                flags=re.IGNORECASE,
            ).strip().upper()
            stripped = chip_key.lstrip("0")
            if stripped and re.fullmatch(r"[0-9A-F]{1,12}", stripped):
                chip_id = stripped.zfill(12)
            else:
                chip_id = chip_key or stem.upper()

            if chip_id in latest_by_chip:
                duplicate_overwritten += 1
            latest_by_chip[chip_id] = (full_p, content)

        extracted_files: List[str] = []
        for chip_id in sorted(latest_by_chip.keys()):
            _, content = latest_by_chip[chip_id]
            safe_id = chip_id.replace("/", "_").replace("\\", "_")
            out_path = os.path.join(dst_abs, f"{safe_id}-calibration-data.txt")
            with open(out_path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            extracted_files.append(out_path)

        return {
            "source_dir": src_abs,
            "target_dir": dst_abs,
            "scanned_files": scanned_valid,
            "unique_chips": len(extracted_files),
            "duplicate_overwritten": duplicate_overwritten,
            "extracted_files": extracted_files,
        }

    @classmethod
    def batch_patch_register_files(
        cls,
        target_txt_files: List[str],
        global_updates: Optional[Dict[str, str]] = None,
        per_chip_config_dir: Optional[str] = None,
        output_dir: Optional[str] = None,
        in_place: bool = False,
    ) -> Dict[str, Any]:
        """
        批量精准修改寄存器 TXT 文件:
        - 支持两种模式:
          1. 按芯片名自动匹配 (per_chip_config_dir): 自动兼容单 Calibration_Registers 目录及
             上层多 LOT 目录下的全部 Calibration_Registers 文件夹，读取每颗芯片标定寄存器并精准写回。
          2. 统一规则模式 (global_updates): 将指定的寄存器映射 (如 {"5b": "02"}) 应用到全部选中 txt 文件。
        - 只修改命中地址行的数值，不改动文件中任何其他寄存器或格式。
        """
        # 预索引 per_chip_config_dir (含多 LOT 下全部 Calibration_Registers) 配置文件
        chip_configs: Dict[str, Dict[str, str]] = (
            cls.index_per_chip_config_dir(per_chip_config_dir)
            if per_chip_config_dir
            else {}
        )

        results = []
        modified_files = 0
        total_replacements = 0
        skipped_files = 0

        for src_path in target_txt_files:
            if not os.path.isfile(src_path):
                continue
            fname = os.path.basename(src_path)
            stem = os.path.splitext(fname)[0]
            updates_to_apply: Optional[Dict[str, str]] = None

            if per_chip_config_dir and chip_configs:
                stem_u = stem.upper()
                matched_cfg = None
                if stem_u in chip_configs:
                    matched_cfg = chip_configs[stem_u]
                else:
                    # 尝试前缀/包含匹配 (例如 000300020001-before.txt 匹配 000300020001)
                    for ck, cfg in chip_configs.items():
                        if ck and (stem_u.startswith(ck) or ck in stem_u):
                            matched_cfg = cfg
                            break
                if matched_cfg is not None:
                    # 支持每颗芯片标定寄存器 + 附加统一修改寄存器 (如默认 3D F1 等，不止 6 处)
                    updates_to_apply = dict(matched_cfg)
                    if global_updates:
                        updates_to_apply.update(global_updates)
            elif global_updates:
                updates_to_apply = dict(global_updates)

            if not updates_to_apply:
                skipped_files += 1
                results.append({
                    "source": src_path,
                    "output": None,
                    "replaced_count": 0,
                    "changes": [],
                    "status": "Skipped(未匹配到对应芯片配置)",
                })
                continue

            if in_place:
                out_path = src_path
            else:
                out_root = output_dir or os.path.join(os.path.dirname(os.path.abspath(src_path)), "after-calibration")
                os.makedirs(out_root, exist_ok=True)
                ext = os.path.splitext(fname)[1] or ".txt"
                if stem.lower().endswith("-after-calibration"):
                    out_fname = f"{stem}{ext}"
                else:
                    out_fname = f"{stem}-after-calibration{ext}"
                out_path = os.path.join(out_root, out_fname)

            saved_path, cnt, changes = cls.patch_register_txt_file(src_path, updates_to_apply, output_path=out_path)
            if cnt > 0:
                modified_files += 1
                total_replacements += cnt
            results.append({
                "source": src_path,
                "output": saved_path,
                "replaced_count": cnt,
                "changes": changes,
                "status": "Updated" if cnt > 0 else "NoMatchingAddress",
            })

        return {
            "total_files": len(target_txt_files),
            "modified_files": modified_files,
            "skipped_files": skipped_files,
            "total_replacements": total_replacements,
            "details": results,
        }

    # =========================================================================
    # 对称归零离线反推重算 (仅修改 MAXH:55/54, MAX:58/57, MIN:5B/5A 共 6 字节)
    # =========================================================================
    SYMMETRIC_TARGET_ADDRS = ("5b", "5a", "58", "57", "55", "54")

    @classmethod
    def read_register_bytes_from_txt(cls, text: str) -> Dict[str, str]:
        """
        从逐行寄存器 TXT 文本中提取全部 `<2位HEX地址> <2位HEX字节值>` 映射，返回 {addr_lower: VAL_UPPER}。
        与 patch_register_txt_content 保持一致的行匹配规则 (兼容行尾注释/空白与 CRLF/LF)。
        """
        line_re = re.compile(r"^[ \t]*([0-9a-fA-F]{2})[ \t]+([0-9a-fA-F]{2})(?:[^\r\n]*)$")
        regs: Dict[str, str] = {}
        for line in text.splitlines():
            m = line_re.match(line)
            if m:
                regs[m.group(1).lower()] = m.group(2).upper()
        return regs

    @classmethod
    def recalculate_symmetric_registers_from_txt_content(
        cls,
        original_text: str,
        const_numerator: int = DEFAULT_CONST_NUMERATOR,
    ) -> Dict[str, Any]:
        """
        根据现有寄存器 TXT 中的 MAXH(55 54)、MAX(58 57) 和 MIN(5B 5A) 数值:
        1. 拼装原 32 位 ratio = (MAXH << 16) | MAX；
        2. 反推原 16-bit 跨度 span_foc = (961 * 2^20) / ratio - 1 (= max_foc - min_foc)；
        3. 计算半跨度 a = span_foc / 2，取整 a_int = round(a)；
        4. 以 32767 (16'h7FFF) 为中心对称生成:
             new_min_foc = 32767 - a_int  -> 写入 5B 5A
             new_max_foc = 32767 + a_int  -> 中点严格等于 32767
             new_ratio   = round((961 * 2^20) / (new_max_foc - new_min_foc + 1)) -> 写入 55 54 / 58 57
        5. 严格只修改 55/54/58/57/5B/5A 共 6 字节 (全部大写)，绝不修改 3D/3A/39/37/36/69 及任何其他行。
        """
        regs = cls.read_register_bytes_from_txt(original_text)
        missing = [addr.upper() for addr in cls.SYMMETRIC_TARGET_ADDRS if addr not in regs]
        if missing:
            return {
                "ok": False,
                "error": f"缺少必要寄存器地址: {', '.join(missing)}",
            }

        old_maxh_u16 = (int(regs["55"], 16) << 8) | int(regs["54"], 16)
        old_max_u16 = (int(regs["58"], 16) << 8) | int(regs["57"], 16)
        old_min_u16 = (int(regs["5b"], 16) << 8) | int(regs["5a"], 16)
        old_ratio = (old_maxh_u16 << 16) | old_max_u16

        if old_ratio <= 0:
            return {
                "ok": False,
                "error": f"原 MAXH/MAX 组成的 ratio={old_ratio} 非法 (不能为 0)",
            }

        inferred_span_foc = (float(const_numerator) / float(old_ratio)) - 1.0
        if inferred_span_foc < 1.0 or inferred_span_foc > 65534.0:
            return {
                "ok": False,
                "error": (
                    f"反推跨度异常 (span_foc={inferred_span_foc:.2f}，超出 [1, 65534]，"
                    f"可能为未标定默认寄存器 MAXH={old_maxh_u16:04X}/MAX={old_max_u16:04X})"
                ),
            }

        center_code = int(cls.INTERNAL_16BIT_ZERO_CODE)  # 32767 (16'h7FFF)
        inferred_old_max_foc = float(old_min_u16) + inferred_span_foc
        old_mid_foc = (float(old_min_u16) + inferred_old_max_foc) / 2.0
        old_mid_offset = old_mid_foc - float(center_code)

        half_span_a = inferred_span_foc / 2.0
        half_span_a_int = max(1, min(center_code, int(round(half_span_a))))

        new_min_u16 = center_code - half_span_a_int
        new_max_foc = center_code + half_span_a_int
        new_span_foc = new_max_foc - new_min_u16  # 2 * half_span_a_int

        new_ratio = max(
            0,
            min(0xFFFFFFFF, int(round(float(const_numerator) / (float(new_span_foc) + 1.0)))),
        )
        new_maxh_u16 = (new_ratio >> 16) & 0xFFFF
        new_max_u16 = new_ratio & 0xFFFF

        register_updates = {
            "5b": f"{(new_min_u16 >> 8) & 0xFF:02X}",
            "5a": f"{new_min_u16 & 0xFF:02X}",
            "58": f"{(new_max_u16 >> 8) & 0xFF:02X}",
            "57": f"{new_max_u16 & 0xFF:02X}",
            "55": f"{(new_maxh_u16 >> 8) & 0xFF:02X}",
            "54": f"{new_maxh_u16 & 0xFF:02X}",
        }

        updated_text, replace_count, changes = cls.patch_register_txt_content(original_text, register_updates)

        return {
            "ok": True,
            "error": "",
            "old_min_u16": old_min_u16,
            "old_min_hex": f"{old_min_u16:04X}",
            "old_maxh_u16": old_maxh_u16,
            "old_maxh_hex": f"{old_maxh_u16:04X}",
            "old_max_u16": old_max_u16,
            "old_max_hex": f"{old_max_u16:04X}",
            "old_ratio": old_ratio,
            "old_ratio_hex": f"{old_ratio:08X}",
            "inferred_span_foc": inferred_span_foc,
            "inferred_old_max_foc": inferred_old_max_foc,
            "old_mid_foc": old_mid_foc,
            "old_mid_offset": old_mid_offset,
            "half_span_a": half_span_a,
            "half_span_a_int": half_span_a_int,
            "new_min_u16": new_min_u16,
            "new_min_hex": f"{new_min_u16:04X}",
            "new_max_foc": new_max_foc,
            "new_max_foc_hex": f"{new_max_foc:04X}",
            "new_mid_foc": float(center_code),
            "new_span_foc": new_span_foc,
            "new_ratio": new_ratio,
            "new_ratio_hex": f"{new_ratio:08X}",
            "new_maxh_u16": new_maxh_u16,
            "new_maxh_hex": f"{new_maxh_u16:04X}",
            "new_max_u16": new_max_u16,
            "new_max_hex": f"{new_max_u16:04X}",
            "register_updates": register_updates,
            "updated_text": updated_text,
            "replaced_count": replace_count,
            "changes": changes,
        }

    @classmethod
    def batch_recalculate_symmetric_register_files(
        cls,
        target_txt_files: List[str],
        output_dir: Optional[str] = None,
        in_place: bool = False,
        const_numerator: int = DEFAULT_CONST_NUMERATOR,
        export_summary_csv: bool = True,
    ) -> Dict[str, Any]:
        """
        批量对现有寄存器 TXT 执行“反推半跨度 a 并基于 32767 对称重算 MAXH/MAX/MIN”:
        - 严格只修改 55/54/58/57/5B/5A 共 6 字节 (全部大写)，不修改其它任何寄存器或格式；
        - 另存时保持原文件名不变，存入新建输出目录 (默认源目录/symmetric-recalc)；
        - 自动导出汇总对照 CSV (UTF-8-SIG，纯数字前导零防 Excel 丢失)。
        """
        results: List[Dict[str, Any]] = []
        csv_rows: List[Dict[str, Any]] = []
        modified_files = 0
        skipped_files = 0
        total_replacements = 0
        used_out_paths = set()
        first_out_dir: Optional[str] = None

        for src_path in target_txt_files:
            if not os.path.isfile(src_path):
                continue

            fname = os.path.basename(src_path)
            stem = os.path.splitext(fname)[0]
            chip_id = re.sub(
                r"(_cal_registers|-calibration-data|_calibration_data|-after-calibration|_after_calibration|-cal)$",
                "",
                stem,
                flags=re.IGNORECASE,
            )

            with open(src_path, "r", encoding="utf-8", errors="ignore", newline="") as f:
                orig_text = f.read()

            calc = cls.recalculate_symmetric_registers_from_txt_content(
                orig_text,
                const_numerator=const_numerator,
            )

            if not calc.get("ok"):
                skipped_files += 1
                err_msg = calc.get("error", "未知异常")
                results.append({
                    "source": src_path,
                    "output": None,
                    "replaced_count": 0,
                    "changes": [],
                    "status": f"Skipped({err_msg})",
                    "calc": calc,
                })
                csv_rows.append({
                    "文件名": fname,
                    "芯片标识": f"\t{chip_id}" if (chip_id.isdigit() and len(chip_id) >= 4) else chip_id,
                    "状态": "Skipped",
                    "原_MIN(5B5A)": "-",
                    "原_MAXH(5554)": "-",
                    "原_MAX(5857)": "-",
                    "原_RATIO_HEX": "-",
                    "反推跨度_span_foc": "-",
                    "半跨度_a": "-",
                    "半跨度取整_a_int": "-",
                    "原中点_mid_foc": "-",
                    "原零偏_mid_offset": "-",
                    "新_MIN(5B5A)": "-",
                    "新_MAX_FOC(32767+a)": "-",
                    "新_MAXH(5554)": "-",
                    "新_MAX(5857)": "-",
                    "新_RATIO_HEX": "-",
                    "新_5B": "-",
                    "新_5A": "-",
                    "新_58": "-",
                    "新_57": "-",
                    "新_55": "-",
                    "新_54": "-",
                    "替换字节数": 0,
                    "变更明细": "",
                    "输出路径": "",
                    "备注": err_msg,
                })
                continue

            if in_place:
                out_path = os.path.abspath(src_path)
            else:
                out_root = os.path.abspath(
                    output_dir or os.path.join(os.path.dirname(os.path.abspath(src_path)), "symmetric-recalc")
                )
                os.makedirs(out_root, exist_ok=True)
                # 保持原文件名不变；仅当同批次跨子目录出现完全同名文件时附加父目录名防覆盖
                candidate = os.path.join(out_root, fname)
                if os.path.normcase(candidate) in used_out_paths:
                    parent_tag = os.path.basename(os.path.dirname(os.path.abspath(src_path))) or "dup"
                    candidate = os.path.join(out_root, parent_tag, fname)
                    os.makedirs(os.path.dirname(candidate), exist_ok=True)
                out_path = candidate

            used_out_paths.add(os.path.normcase(out_path))
            if not first_out_dir:
                first_out_dir = os.path.dirname(out_path)

            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, "w", encoding="utf-8", newline="") as f:
                f.write(calc["updated_text"])

            cnt = int(calc["replaced_count"])
            if cnt > 0:
                modified_files += 1
                total_replacements += cnt

            reg_upd = calc["register_updates"]
            results.append({
                "source": src_path,
                "output": out_path,
                "replaced_count": cnt,
                "changes": calc["changes"],
                "status": "Updated" if cnt > 0 else "NoMatchingAddress",
                "calc": calc,
            })
            csv_rows.append({
                "文件名": fname,
                "芯片标识": f"\t{chip_id}" if (chip_id.isdigit() and len(chip_id) >= 4) else chip_id,
                "状态": "Updated" if cnt > 0 else "NoMatchingAddress",
                "原_MIN(5B5A)": calc["old_min_hex"],
                "原_MAXH(5554)": calc["old_maxh_hex"],
                "原_MAX(5857)": calc["old_max_hex"],
                "原_RATIO_HEX": calc["old_ratio_hex"],
                "反推跨度_span_foc": f"{calc['inferred_span_foc']:.2f}",
                "半跨度_a": f"{calc['half_span_a']:.2f}",
                "半跨度取整_a_int": calc["half_span_a_int"],
                "原中点_mid_foc": f"{calc['old_mid_foc']:.2f}",
                "原零偏_mid_offset": f"{calc['old_mid_offset']:+.2f}",
                "新_MIN(5B5A)": calc["new_min_hex"],
                "新_MAX_FOC(32767+a)": calc["new_max_foc"],
                "新_MAXH(5554)": calc["new_maxh_hex"],
                "新_MAX(5857)": calc["new_max_hex"],
                "新_RATIO_HEX": calc["new_ratio_hex"],
                "新_5B": reg_upd["5b"],
                "新_5A": reg_upd["5a"],
                "新_58": reg_upd["58"],
                "新_57": reg_upd["57"],
                "新_55": reg_upd["55"],
                "新_54": reg_upd["54"],
                "替换字节数": cnt,
                "变更明细": "; ".join(calc["changes"]),
                "输出路径": out_path,
                "备注": "已以32767对称归零重算(仅修改55/54/58/57/5B/5A)",
            })

        summary_csv_path: Optional[str] = None
        if export_summary_csv and csv_rows:
            if output_dir and not in_place:
                csv_dir = os.path.abspath(output_dir)
            elif first_out_dir:
                csv_dir = first_out_dir
            elif target_txt_files:
                base_dir = os.path.dirname(os.path.abspath(target_txt_files[0]))
                csv_dir = base_dir if in_place else os.path.join(base_dir, "symmetric-recalc")
            else:
                csv_dir = None

            if csv_dir:
                os.makedirs(csv_dir, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                summary_csv_path = os.path.join(csv_dir, f"Symmetric_Recalc_Summary_{ts}.csv")
                fieldnames = list(csv_rows[0].keys())
                with open(summary_csv_path, "w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.DictWriter(f, fieldnames=fieldnames)
                    writer.writeheader()
                    writer.writerows(csv_rows)

        return {
            "total_files": len(target_txt_files),
            "modified_files": modified_files,
            "skipped_files": skipped_files,
            "total_replacements": total_replacements,
            "output_dir": first_out_dir,
            "summary_csv": summary_csv_path,
            "details": results,
        }

    @staticmethod
    def set_cfg22_trim_enable(original_cfg22_val: int) -> int:
        """
        将 CFG22 寄存器的第 13 位 (CFG22<13>) 置 1 (TRIM 使能)
        """
        return original_cfg22_val | (1 << 13)

    def update_mtp_content(self, original_text: str, adj_hex: str) -> Tuple[str, int]:
        """
        在 MTP 模板文本中执行定位与替换:
        1. 替换 6 处修调寄存器值 (MIN, MAX, MAXH 及其镜像行) 为 adj_hex
        2. 将 CFG22<13> 配置为 1 (开启标定 TRIM 使能)
        返回: (更新后文本, 替换点计数)
        """
        updated_lines = []
        replace_count = 0
        lines = original_text.splitlines()

        addr_patterns = [
            re.compile(r"\b5b\s+5a\b", re.IGNORECASE),
            re.compile(r"\b58\s+57\b", re.IGNORECASE),
            re.compile(r"\b55\s+54\b", re.IGNORECASE),
        ]
        cfg22_pattern = re.compile(r"\bCFG22\b", re.IGNORECASE)

        for line in lines:
            new_line = line

            # 1. 检查是否为 ADJ 目标地址行或包含 ADJ 默认值的行
            is_target_addr = any(p.search(line) for p in addr_patterns)
            if is_target_addr:
                # 匹配形如 16h0, 16h0000, 16h3c10, 0x0000 等 16 进制值并替换
                if re.search(r"16h[0-9a-fA-F]+", line):
                    new_line = re.sub(r"16h[0-9a-fA-F]+", f"16h{adj_hex}", line, count=1)
                    replace_count += 1
                elif re.search(r"0x[0-9a-fA-F]+", line):
                    new_line = re.sub(r"0x[0-9a-fA-F]+", f"0x{adj_hex}", line, count=1)
                    replace_count += 1

            # 2. 检查 CFG22 控制位
            if cfg22_pattern.search(line):
                # 提取当前 CFG22 读数并置位第 13 位
                m_16h = re.search(r"16h([0-9a-fA-F]+)", line)
                m_0x = re.search(r"0x([0-9a-fA-F]+)", line)
                if m_16h:
                    curr_val = int(m_16h.group(1), 16)
                    new_val = self.set_cfg22_trim_enable(curr_val)
                    new_line = re.sub(r"16h[0-9a-fA-F]+", f"16h{new_val:04X}", line, count=1)
                    replace_count += 1
                elif m_0x:
                    curr_val = int(m_0x.group(1), 16)
                    new_val = self.set_cfg22_trim_enable(curr_val)
                    new_line = re.sub(r"0x[0-9a-fA-F]+", f"0x{new_val:04X}", line, count=1)
                    replace_count += 1

            updated_lines.append(new_line)

        return "\n".join(updated_lines), replace_count

    def process_mtp_template(self, template_path: str, output_path: str, adj_hex: str) -> bool:
        """
        读取 template_path，定位替换后写入 output_path
        """
        if not os.path.exists(template_path):
            raise FileNotFoundError(f"MTP 标定模板未找到: {template_path}")

        with open(template_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        updated_content, replace_count = self.update_mtp_content(content, adj_hex)

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(updated_content)

        return replace_count > 0
